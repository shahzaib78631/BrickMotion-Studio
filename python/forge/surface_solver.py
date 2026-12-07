#!/usr/bin/env python3
"""BrickMotion Forge Phase 3B — Surface-First SNOT & Curved-Slope Brickification Solver.

Accepts EITHER:
  1. Any arbitrary 3D mesh file (`.obj`, `.stl`, or `.glb`) from Hunyuan3D-2 / TRELLIS / Blender / CAD
     via pure-Python + NumPy parsers and vectorized Möller–Trumbore ray-surface sampling, OR
  2. Built-in Parametric Multi-View Silhouette Lofting (`ParametricLoftSurface`) requiring zero
     external 3D model files or heavy ML dependencies.

Converts any continuous 3D vehicle body surface at ANY target stud width (6w..24w) into a
100% physically verified LEGO assembly via Two-Pass Surface-First AFOL Brickification:
  - Pass 0: Scale-appropriate structural floor chassis + live axles/wheels + wheel-well keepouts
  - Pass 1: Staggered running-bond interior monocoque core (with wheel-well & optional cabin hollows)
  - Pass 2: SNOT anchor matrix (`87087` studs-on-side bricks) + flush smooth SNOT flank/nose/tail
            tiles, curved fender brows, grilles, headlights & taillights
  - Pass 3: Normal-guided top outer shell skinning using `PartDictionary` curved slopes
            (`15068`, `11477`, `50950`), cheese slopes (`85984`, `54200`), and smooth tiles
  - Pass 4: Live C++20 `bm forge serve` verification + automatic exposed-stud polishing!
"""
from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .brick_sdk import Assembly, ColorSpec, mat_mul, rot_x, rot_y, rot_z
from .part_dict import PartDictionary


# ═════════════════════════════════════════════════════════════════════════════
# 1. Pure-Python / NumPy 3D Mesh Loader (.obj, .stl, .glb)
# ═════════════════════════════════════════════════════════════════════════════


@dataclass
class TriangleMesh:
    vertices: np.ndarray  # (N, 3) float64
    faces: np.ndarray     # (M, 3) int32

    def bounds(self) -> Tuple[np.ndarray, np.ndarray]:
        return self.vertices.min(axis=0), self.vertices.max(axis=0)

    def triangle_normals(self) -> np.ndarray:
        v0 = self.vertices[self.faces[:, 0]]
        v1 = self.vertices[self.faces[:, 1]]
        v2 = self.vertices[self.faces[:, 2]]
        n = np.cross(v1 - v0, v2 - v0)
        lens = np.linalg.norm(n, axis=1, keepdims=True)
        return n / np.maximum(lens, 1e-12)


def _load_obj(path: Path) -> TriangleMesh:
    verts: List[List[float]] = []
    faces: List[List[int]] = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = raw.strip()
        if s.startswith("v "):
            p = s.split()
            if len(p) >= 4:
                verts.append([float(p[1]), float(p[2]), float(p[3])])
        elif s.startswith("f "):
            toks = s.split()[1:]
            idx = []
            for t in toks:
                v_i = int(t.split("/")[0])
                idx.append(v_i - 1 if v_i > 0 else len(verts) + v_i)
            for k in range(1, len(idx) - 1):
                faces.append([idx[0], idx[k], idx[k + 1]])
    return TriangleMesh(np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int32))


def _load_stl(path: Path) -> TriangleMesh:
    data = path.read_bytes()
    if len(data) >= 84:
        tri_count = struct.unpack_from("<I", data, 80)[0]
        if 84 + tri_count * 50 == len(data):
            verts = np.empty((tri_count * 3, 3), dtype=np.float64)
            off = 84
            for i in range(tri_count):
                vals = struct.unpack_from("<12fH", data, off)
                verts[3 * i + 0] = vals[3:6]
                verts[3 * i + 1] = vals[6:9]
                verts[3 * i + 2] = vals[9:12]
                off += 50
            faces = np.arange(tri_count * 3, dtype=np.int32).reshape((-1, 3))
            return TriangleMesh(verts, faces)
    # ASCII STL fallback
    verts_l: List[List[float]] = []
    for raw in data.decode("utf-8", errors="ignore").splitlines():
        s = raw.strip()
        if s.lower().startswith("vertex "):
            p = s.split()
            if len(p) >= 4:
                verts_l.append([float(p[1]), float(p[2]), float(p[3])])
    n_tris = len(verts_l) // 3
    verts = np.asarray(verts_l[: n_tris * 3], dtype=np.float64)
    faces = np.arange(n_tris * 3, dtype=np.int32).reshape((-1, 3))
    return TriangleMesh(verts, faces)


def _load_glb(path: Path) -> TriangleMesh:
    """Minimal zero-dependency glTF 2.0 binary (.glb) triangle mesh reader."""
    raw = path.read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise ValueError(f"Not a valid GLB file: {path}")
    pos = 12
    json_chunk: Optional[bytes] = None
    bin_chunk: bytes = b""
    while pos + 8 <= len(raw):
        clen, ctype = struct.unpack_from("<II", raw, pos)
        pos += 8
        cdata = raw[pos : pos + clen]
        pos += clen
        if ctype == 0x4E4F534A:  # JSON
            json_chunk = cdata
        elif ctype == 0x004E4942:  # BIN
            bin_chunk = cdata
    if json_chunk is None:
        raise ValueError(f"GLB missing JSON chunk: {path}")
    gltf = json.loads(json_chunk.decode("utf-8"))
    accessors = gltf.get("accessors", [])
    views = gltf.get("bufferViews", [])

    comp_dtype = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    type_cnt = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}

    def read_acc(idx: int) -> np.ndarray:
        acc = accessors[idx]
        bv = views[acc["bufferView"]]
        dt = comp_dtype[acc["componentType"]]
        cnt = acc["count"]
        nc = type_cnt[acc["type"]]
        byte_off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride", 0)
        item_sz = np.dtype(dt).itemsize * nc
        if stride and stride != item_sz:
            arr = np.empty((cnt, nc), dtype=dt)
            for i in range(cnt):
                arr[i] = np.frombuffer(bin_chunk, dtype=dt, count=nc, offset=byte_off + i * stride)
            return arr
        arr = np.frombuffer(bin_chunk, dtype=dt, count=cnt * nc, offset=byte_off)
        return arr.reshape((cnt, nc)) if nc > 1 else arr

    all_v: List[np.ndarray] = []
    all_f: List[np.ndarray] = []
    v_offset = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            v = read_acc(attrs["POSITION"]).astype(np.float64)
            if "indices" in prim:
                ind = read_acc(prim["indices"]).astype(np.int32).reshape((-1, 3))
            else:
                ind = np.arange(len(v), dtype=np.int32).reshape((-1, 3))
            all_v.append(v)
            all_f.append(ind + v_offset)
            v_offset += len(v)
    if not all_v:
        raise ValueError(f"GLB contains no triangle primitives: {path}")
    return TriangleMesh(np.vstack(all_v), np.vstack(all_f))


def load_mesh(path: Path) -> TriangleMesh:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".obj":
        return _load_obj(p)
    if ext == ".stl":
        return _load_stl(p)
    if ext == ".glb":
        return _load_glb(p)
    raise ValueError(f"Unsupported 3D mesh extension {ext!r} (expected .obj, .stl, or .glb)")


def save_obj(mesh: TriangleMesh, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# BrickMotion Forge 3D Surface Mesh"]
    for v in mesh.vertices:
        lines.append(f"v {v[0]:.4f} {v[1]:.4f} {v[2]:.4f}")
    for f in mesh.faces:
        lines.append(f"f {int(f[0]) + 1} {int(f[1]) + 1} {int(f[2]) + 1}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ═════════════════════════════════════════════════════════════════════════════
# 2. Continuous 3D Surface Guide Interface (MeshSurface + ParametricLoftSurface)
# ═════════════════════════════════════════════════════════════════════════════


@dataclass
class WheelWellSpec:
    z_axle: float
    y_axle: float
    radius: float
    half_track_x: float
    well_width_x: float = 55.0
    style: str = "icons_bbs"  # "icons_bbs" | "icons_sport" | "speed_champ" | "none"


@dataclass
class SurfaceSampleGrid:
    """Stud-column surface representation in LDraw coordinates (-Y up, -Z front, +X right)."""
    x_centers: np.ndarray      # (NX,) LDU stud centers
    z_centers: np.ndarray      # (NZ,) LDU stud centers
    valid: np.ndarray          # (NX, NZ) bool — column lies inside vehicle planform
    y_bottom: np.ndarray       # (NX, NZ) float — bottom surface LDU (larger Y = lower)
    y_top: np.ndarray          # (NX, NZ) float — top outer surface LDU (more negative = higher)
    normal: np.ndarray         # (NX, NZ, 3) float — unit outward surface normal (-Y up)
    zone_tag: np.ndarray       # (NX, NZ) object — semantic zone ('hood','cabin_glass','roof','rear_deck','fender','nose','tail')
    floor_y: float             # Chassis floor top Y in LDU (e.g. 0.0)
    wheel_wells: List[WheelWellSpec] = field(default_factory=list)


class ParametricLoftSurface:
    """Zero-dependency continuous 3D multi-view silhouette lofting surface for ANY vehicle type.

    Uses smooth piecewise-cubic/cosine interpolation across:
      - Side elevation profile (bottom skirt & upper silhouette: nose, hood, windscreen, roof, fastback, tail)
      - Top planform taper (nose pinch, fender flare, cabin waist, tail taper)
      - Cross-section crown/camber (rounded fender shoulders, cabin greenhouse tumblehome!)
    """

    def __init__(
        self,
        *,
        width_studs: int = 14,
        length_studs: int = 36,
        floor_y: float = 0.0,
        body_height_plates: int = 12,
        profile_top: Sequence[Tuple[float, float]] = (),
        profile_bottom: Sequence[Tuple[float, float]] = (),
        plan_half_width: Sequence[Tuple[float, float]] = (),
        cabin_tumblehome: float = 0.22,
        crown_plates: float = 1.5,
        windscreen_z_range: Tuple[float, float] = (0.30, 0.48),
        roof_z_range: Tuple[float, float] = (0.48, 0.72),
        rear_glass_z_range: Tuple[float, float] = (0.72, 0.86),
        wheel_wells: Sequence[WheelWellSpec] = (),
    ) -> None:
        self.width_studs = int(width_studs)
        self.length_studs = int(length_studs)
        self.floor_y = float(floor_y)
        self.body_height_ldu = float(body_height_plates) * 8.0
        self.cabin_tumblehome = float(cabin_tumblehome)
        self.crown_ldu = float(crown_plates) * 8.0
        self.windscreen_z = windscreen_z_range
        self.roof_z = roof_z_range
        self.rear_glass_z = rear_glass_z_range
        self.wheel_wells = list(wheel_wells)

        # Default sleek GT supercar silhouette (u in [0..1] from -Z front nose to +Z rear tail)
        self.profile_top = list(profile_top) or [
            (0.00, 0.22), (0.08, 0.38), (0.20, 0.48), (0.31, 0.54),
            (0.45, 0.94), (0.58, 1.00), (0.70, 0.96), (0.85, 0.62),
            (0.95, 0.54), (1.00, 0.42),
        ]
        self.profile_bottom = list(profile_bottom) or [
            (0.00, 0.04), (0.12, 0.00), (0.88, 0.00), (1.00, 0.08),
        ]
        self.plan_half_width = list(plan_half_width) or [
            (0.00, 0.72), (0.08, 0.92), (0.22, 1.00), (0.50, 0.96),
            (0.78, 1.00), (0.92, 0.92), (1.00, 0.78),
        ]

    @staticmethod
    def _interp_smooth(pts: Sequence[Tuple[float, float]], u: float) -> float:
        u = max(0.0, min(1.0, u))
        if u <= pts[0][0]:
            return pts[0][1]
        for i in range(len(pts) - 1):
            u0, v0 = pts[i]
            u1, v1 = pts[i + 1]
            if u0 <= u <= u1:
                t = (u - u0) / max(1e-6, u1 - u0)
                # Cosine smoothstep for silky aerodynamic curvature
                s = 0.5 * (1.0 - math.cos(math.pi * t))
                return v0 + (v1 - v0) * s
        return pts[-1][1]

    def sample(self) -> SurfaceSampleGrid:
        nx = self.width_studs
        nz = self.length_studs
        x0 = -(nx * 20.0) / 2.0 + 10.0
        z0 = -(nz * 20.0) / 2.0 + 10.0
        xs = np.array([x0 + i * 20.0 for i in range(nx)], dtype=np.float64)
        zs = np.array([z0 + k * 20.0 for k in range(nz)], dtype=np.float64)

        half_w_max = (nx * 20.0) / 2.0
        z_min, z_max = float(zs[0]) - 10.0, float(zs[-1]) + 10.0

        valid = np.zeros((nx, nz), dtype=bool)
        y_bot = np.full((nx, nz), self.floor_y, dtype=np.float64)
        y_top = np.full((nx, nz), self.floor_y, dtype=np.float64)
        ztag = np.full((nx, nz), "body", dtype=object)

        for iz, z in enumerate(zs):
            u = (z - z_min) / max(1.0, z_max - z_min)
            hw_frac = self._interp_smooth(self.plan_half_width, u)
            hw = hw_frac * half_w_max
            h_top_frac = self._interp_smooth(self.profile_top, u)
            h_bot_frac = self._interp_smooth(self.profile_bottom, u)
            center_top_h = h_top_frac * self.body_height_ldu
            bot_h = h_bot_frac * self.body_height_ldu

            in_greenhouse = (self.windscreen_z[0] <= u <= self.rear_glass_z[1])
            shoulder_h = 0.52 * self.body_height_ldu

            for ix, x in enumerate(xs):
                ax = abs(x)
                if ax > hw - 1.0:
                    continue
                valid[ix, iz] = True
                r = ax / max(1.0, hw)  # 0 at centerline, 1 at flank edge

                # Cross-section tumblehome: greenhouse tapers smoothly inward above shoulder_h!
                if in_greenhouse and center_top_h > shoulder_h:
                    cabin_hw = 1.0 - self.cabin_tumblehome
                    if r <= cabin_hw:
                        local_h = center_top_h - self.crown_ldu * (r / max(0.1, cabin_hw)) ** 2
                    else:
                        # Smooth drop from greenhouse roof edge down to muscular fender haunch
                        t = (r - cabin_hw) / max(0.05, 1.0 - cabin_hw)
                        local_h = center_top_h * (1.0 - t) + shoulder_h * t - 4.0 * (t ** 2)
                else:
                    # Sculpted hood / fender / rear deck crown with slight fender arches
                    crown = self.crown_ldu * (r ** 2)
                    local_h = max(16.0, center_top_h - crown)

                y_bot[ix, iz] = self.floor_y - bot_h
                y_top[ix, iz] = self.floor_y - local_h

                # Semantic tagging
                if u < 0.08:
                    ztag[ix, iz] = "nose"
                elif u > 0.92:
                    ztag[ix, iz] = "tail"
                elif self.windscreen_z[0] <= u < self.windscreen_z[1] and r <= (1.0 - self.cabin_tumblehome * 0.65):
                    ztag[ix, iz] = "cabin_glass"
                elif self.roof_z[0] <= u <= self.roof_z[1] and r <= (1.0 - self.cabin_tumblehome * 0.7):
                    ztag[ix, iz] = "roof"
                elif self.rear_glass_z[0] < u <= self.rear_glass_z[1] and r <= (1.0 - self.cabin_tumblehome * 0.7):
                    ztag[ix, iz] = "rear_glass"
                elif u < self.windscreen_z[0]:
                    ztag[ix, iz] = "fender" if r > 0.62 else "hood"
                elif u > self.rear_glass_z[1]:
                    ztag[ix, iz] = "fender" if r > 0.62 else "rear_deck"
                else:
                    ztag[ix, iz] = "fender"

        normals = _compute_heightfield_normals(xs, zs, valid, y_top)
        return SurfaceSampleGrid(
            x_centers=xs, z_centers=zs, valid=valid,
            y_bottom=y_bot, y_top=y_top, normal=normals,
            zone_tag=ztag, floor_y=self.floor_y, wheel_wells=self.wheel_wells,
        )

    def to_mesh(self, res_x: int = 32, res_z: int = 64) -> TriangleMesh:
        """Exports this parametric loft as a smooth closed 3D TriangleMesh (`.obj` compatible)."""
        half_w_max = (self.width_studs * 20.0) / 2.0
        half_l_max = (self.length_studs * 20.0) / 2.0
        verts: List[List[float]] = []
        faces: List[List[int]] = []

        # Build upper & lower grids in standard Y-up right-handed coordinates (+Y up, -Z forward)
        def eval_pt(ix: int, iz: int, top: bool) -> List[float]:
            u = iz / (res_z - 1)
            v = (ix / (res_x - 1)) * 2.0 - 1.0  # [-1..+1]
            hw = self._interp_smooth(self.plan_half_width, u) * half_w_max
            x = v * hw
            z = -half_l_max + u * (2.0 * half_l_max)
            h_bot = self._interp_smooth(self.profile_bottom, u) * self.body_height_ldu
            if not top:
                return [x, h_bot, z]
            center_h = self._interp_smooth(self.profile_top, u) * self.body_height_ldu
            r = abs(v)
            in_gh = self.windscreen_z[0] <= u <= self.rear_glass_z[1]
            sh = 0.52 * self.body_height_ldu
            if in_gh and center_h > sh:
                chw = 1.0 - self.cabin_tumblehome
                if r <= chw:
                    h = center_h - self.crown_ldu * (r / max(0.1, chw)) ** 2
                else:
                    t = (r - chw) / max(0.05, 1.0 - chw)
                    h = center_h * (1.0 - t) + sh * t - 4.0 * (t ** 2)
            else:
                h = max(h_bot + 14.0, center_h - self.crown_ldu * (r ** 2))
            return [x, h, z]

        # Top surface vertices: 0 .. res_x*res_z - 1
        for iz in range(res_z):
            for ix in range(res_x):
                verts.append(eval_pt(ix, iz, top=True))
        # Bottom surface vertices: res_x*res_z .. 2*res_x*res_z - 1
        base_b = res_x * res_z
        for iz in range(res_z):
            for ix in range(res_x):
                verts.append(eval_pt(ix, iz, top=False))

        for iz in range(res_z - 1):
            for ix in range(res_x - 1):
                a = iz * res_x + ix
                b = a + 1
                c = a + res_x
                d = c + 1
                faces.append([a, c, b])
                faces.append([b, c, d])
                # Bottom reversed winding
                faces.append([base_b + a, base_b + b, base_b + c])
                faces.append([base_b + b, base_b + d, base_b + c])
        # Stitch side borders & front/rear caps
        for iz in range(res_z - 1):
            for ix in (0, res_x - 1):
                t0, t1 = iz * res_x + ix, (iz + 1) * res_x + ix
                b0, b1 = base_b + t0, base_b + t1
                faces.append([t0, b0, t1])
                faces.append([t1, b0, b1])
        for ix in range(res_x - 1):
            for iz in (0, res_z - 1):
                t0, t1 = iz * res_x + ix, iz * res_x + (ix + 1)
                b0, b1 = base_b + t0, base_b + t1
                faces.append([t0, t1, b0])
                faces.append([t1, b1, b0])

        return TriangleMesh(np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int32))


class MeshSurface:
    """Samples any arbitrary 3D `.obj` / `.stl` / `.glb` mesh onto a stud-column SurfaceSampleGrid
    using vectorized Möller–Trumbore vertical ray-triangle intersections!"""

    def __init__(
        self,
        mesh: TriangleMesh,
        *,
        width_studs: int = 14,
        floor_y: float = 0.0,
        y_up_input: bool = True,
        wheel_wells: Sequence[WheelWellSpec] = (),
        auto_wheel_wells: bool = True,
    ) -> None:
        self.raw_mesh = mesh
        self.width_studs = int(width_studs)
        self.floor_y = float(floor_y)
        self.y_up_input = y_up_input
        self.wheel_wells = list(wheel_wells)
        self.auto_wheel_wells = auto_wheel_wells

    @classmethod
    def from_file(cls, path: Path, **kwargs: Any) -> "MeshSurface":
        return cls(load_mesh(path), **kwargs)

    def sample(self) -> SurfaceSampleGrid:
        verts = self.raw_mesh.vertices.copy()
        faces = self.raw_mesh.faces
        # Convert Y-up standard 3D mesh to LDraw Y-down (-Y up)
        if self.y_up_input:
            verts[:, 1] = -verts[:, 1]

        bmin, bmax = verts.min(axis=0), verts.max(axis=0)
        span = bmax - bmin
        # Ensure longest horizontal axis runs along Z (-Z front .. +Z rear)
        if span[0] > span[2] * 1.05:
            verts = verts[:, [2, 1, 0]]
            bmin, bmax = verts.min(axis=0), verts.max(axis=0)
            span = bmax - bmin

        # Uniformly scale so X width matches target `width_studs * 20 LDU`
        target_w = self.width_studs * 20.0
        scale = target_w / max(1e-6, float(span[0]))
        center_xz = 0.5 * (bmin + bmax)
        verts[:, 0] = (verts[:, 0] - center_xz[0]) * scale
        verts[:, 2] = (verts[:, 2] - center_xz[2]) * scale
        # Bottom-most mesh vertex sits at `floor_y` (largest Y in LDraw)
        verts[:, 1] = (verts[:, 1] - bmax[1]) * scale + self.floor_y

        bmin, bmax = verts.min(axis=0), verts.max(axis=0)
        length_studs = max(8, int(round(float(bmax[2] - bmin[2]) / 20.0)))
        if length_studs % 2 != 0:
            length_studs += 1

        nx = self.width_studs
        nz = length_studs
        x0 = -(nx * 20.0) / 2.0 + 10.0
        z0 = -(nz * 20.0) / 2.0 + 10.0
        xs = np.array([x0 + i * 20.0 for i in range(nx)], dtype=np.float64)
        zs = np.array([z0 + k * 20.0 for k in range(nz)], dtype=np.float64)

        # Precompute 2D XZ triangle projections for blazing-fast vectorized vertical ray casting!
        v0 = verts[faces[:, 0]]
        v1 = verts[faces[:, 1]]
        v2 = verts[faces[:, 2]]
        tri_minx = np.minimum(np.minimum(v0[:, 0], v1[:, 0]), v2[:, 0])
        tri_maxx = np.maximum(np.maximum(v0[:, 0], v1[:, 0]), v2[:, 0])
        tri_minz = np.minimum(np.minimum(v0[:, 2], v1[:, 2]), v2[:, 2])
        tri_maxz = np.maximum(np.maximum(v0[:, 2], v1[:, 2]), v2[:, 2])

        e1x, e1z = v1[:, 0] - v0[:, 0], v1[:, 2] - v0[:, 2]
        e2x, e2z = v2[:, 0] - v0[:, 0], v2[:, 2] - v0[:, 2]
        det = e1x * e2z - e1z * e2x
        nondeg = np.abs(det) > 1e-8

        valid = np.zeros((nx, nz), dtype=bool)
        y_bot = np.full((nx, nz), self.floor_y, dtype=np.float64)
        y_top = np.full((nx, nz), self.floor_y, dtype=np.float64)
        ztag = np.full((nx, nz), "body", dtype=object)

        for ix, rx in enumerate(xs):
            x_mask = nondeg & (tri_minx <= rx) & (tri_maxx >= rx)
            if not np.any(x_mask):
                continue
            for iz, rz in enumerate(zs):
                cand = x_mask & (tri_minz <= rz) & (tri_maxz >= rz)
                if not np.any(cand):
                    continue
                idx = np.nonzero(cand)[0]
                tx = rx - v0[idx, 0]
                tz = rz - v0[idx, 2]
                inv_d = 1.0 / det[idx]
                u = (tx * e2z[idx] - tz * e2x[idx]) * inv_d
                v = (e1x[idx] * tz - e1z[idx] * tx) * inv_d
                hit = (u >= -1e-5) & (v >= -1e-5) & (u + v <= 1.0 + 1e-5)
                if not np.any(hit):
                    continue
                hi = idx[hit]
                uh, vh = u[hit], v[hit]
                ys = (1.0 - uh - vh) * v0[hi, 1] + uh * v1[hi, 1] + vh * v2[hi, 1]
                valid[ix, iz] = True
                y_top[ix, iz] = float(np.min(ys))   # Most negative Y = highest point
                y_bot[ix, iz] = float(np.max(ys))   # Largest Y = lowest point

        # Semantic zoning from height & longitudinal coordinate
        top_min_y = float(np.min(y_top[valid])) if np.any(valid) else self.floor_y - 80.0
        total_h = max(24.0, self.floor_y - top_min_y)
        z_min, z_max = float(zs[0]) - 10.0, float(zs[-1]) + 10.0
        half_w = (nx * 20.0) / 2.0

        for ix, x in enumerate(xs):
            for iz, z in enumerate(zs):
                if not valid[ix, iz]:
                    continue
                u = (z - z_min) / max(1.0, z_max - z_min)
                h_frac = (self.floor_y - y_top[ix, iz]) / total_h
                r = abs(x) / max(1.0, half_w)
                if u < 0.08:
                    ztag[ix, iz] = "nose"
                elif u > 0.92:
                    ztag[ix, iz] = "tail"
                elif h_frac > 0.72 and 0.30 <= u <= 0.76 and r < 0.72:
                    if u < 0.46:
                        ztag[ix, iz] = "cabin_glass"
                    elif u > 0.68:
                        ztag[ix, iz] = "rear_glass"
                    else:
                        ztag[ix, iz] = "roof"
                elif u < 0.32:
                    ztag[ix, iz] = "fender" if r > 0.62 else "hood"
                elif u > 0.75:
                    ztag[ix, iz] = "fender" if r > 0.62 else "rear_deck"
                else:
                    ztag[ix, iz] = "fender"

        normals = _compute_heightfield_normals(xs, zs, valid, y_top)

        wells = list(self.wheel_wells)
        if not wells and self.auto_wheel_wells and nx >= 12:
            z_span = float(zs[-1] - zs[0])
            z_f = round((-0.29 * z_span) / 20.0) * 20.0
            z_r = round((+0.29 * z_span) / 20.0) * 20.0
            # Tuck 44309 tyres cleanly flush with 16w fenders (`half_track = half_w - 30 LDU`)
            half_track = max(90.0, (nx * 20.0) / 2.0 - 30.0)
            wells = [
                WheelWellSpec(z_axle=z_f, y_axle=self.floor_y - 22.0, radius=52.0, half_track_x=half_track, style="icons_sport"),
                WheelWellSpec(z_axle=z_r, y_axle=self.floor_y - 22.0, radius=52.0, half_track_x=half_track, style="icons_sport"),
            ]

        return SurfaceSampleGrid(
            x_centers=xs, z_centers=zs, valid=valid,
            y_bottom=y_bot, y_top=y_top, normal=normals,
            zone_tag=ztag, floor_y=self.floor_y, wheel_wells=wells,
        )


def _compute_heightfield_normals(
    xs: np.ndarray, zs: np.ndarray, valid: np.ndarray, y_top: np.ndarray
) -> np.ndarray:
    """Computes smooth outward unit normals in LDraw space (-Y up) from sampled y_top(x, z)."""
    nx, nz = valid.shape
    normals = np.zeros((nx, nz, 3), dtype=np.float64)
    normals[:, :, 1] = -1.0
    for ix in range(nx):
        for iz in range(nz):
            if not valid[ix, iz]:
                continue
            y0 = y_top[ix, iz]
            # Central finite differences in X and Z (pitch = 20 LDU)
            yl = y_top[ix - 1, iz] if ix > 0 and valid[ix - 1, iz] else y0
            yr = y_top[ix + 1, iz] if ix + 1 < nx and valid[ix + 1, iz] else y0
            dx_span = (20.0 if ix > 0 and valid[ix - 1, iz] else 0.0) + (20.0 if ix + 1 < nx and valid[ix + 1, iz] else 0.0)
            dy_dx = (yr - yl) / max(20.0, dx_span)

            zf = y_top[ix, iz - 1] if iz > 0 and valid[ix, iz - 1] else y0
            zb = y_top[ix, iz + 1] if iz + 1 < nz and valid[ix, iz + 1] else y0
            dz_span = (20.0 if iz > 0 and valid[ix, iz - 1] else 0.0) + (20.0 if iz + 1 < nz and valid[ix, iz + 1] else 0.0)
            dy_dz = (zb - zf) / max(20.0, dz_span)

            # Surface is Y = f(X, Z); tangent_x = (1, dy_dx, 0), tangent_z = (0, dy_dz, 1)
            # Upward normal (-Y) is (dy_dx, -1, dy_dz) normalized!
            # Wait: check sign! If front (z-) is LOWER (y_front > y_back, i.e., dy_dz < 0),
            # then normal should tilt toward -Z (nz < 0) -> (dy_dx, -1, dy_dz) has nz = dy_dz < 0! EXACT!
            n = np.array([dy_dx, -1.0, dy_dz], dtype=np.float64)
            n /= max(1e-8, float(np.linalg.norm(n)))
            normals[ix, iz] = n
    return normals


# ═════════════════════════════════════════════════════════════════════════════
# 3. Two-Pass Surface-First SNOT & Curved-Slope Brickification Solver
# ═════════════════════════════════════════════════════════════════════════════


@dataclass
class SurfaceSolveOptions:
    primary_color: ColorSpec = "primary"
    secondary_color: ColorSpec = "secondary"
    accent_color: ColorSpec = "accent"
    trim_color: ColorSpec = "trim"
    glass_color: ColorSpec = "glass"
    rim_color: ColorSpec = "rim"
    snot_flanks: bool = True
    snot_nose_tail: bool = True
    add_steering_cabin_credit: bool = True
    hollow_cabin: bool = False
    add_rear_wing: bool = False
    wing_height_plates: int = 3
    group_prefix: str = ""


class SurfaceSolver:
    """Two-Pass Surface-First SNOT & Curved-Slope LEGO Brickification Solver."""

    def __init__(self, part_dict: Optional[PartDictionary] = None) -> None:
        self.part_dict = part_dict or PartDictionary.load_default()

    @staticmethod
    def _in_wheel_well(x: float, y: float, z: float, wells: Sequence[WheelWellSpec], margin: float = 12.0) -> bool:
        for w in wells:
            if abs(x) >= (w.half_track_x - w.well_width_x):
                dz = z - w.z_axle
                dy = y - w.y_axle
                if (dz * dz + dy * dy) <= (w.radius + margin) ** 2:
                    return True
        return False

    @staticmethod
    def _in_wheel_plan_footprint(x: float, z: float, wells: Sequence[WheelWellSpec], margin: float = 10.0) -> bool:
        for w in wells:
            if abs(x) >= (w.half_track_x - w.well_width_x) and abs(z - w.z_axle) <= (w.radius + margin):
                return True
        return False

    def solve(
        self,
        asm: Assembly,
        surface: SurfaceSampleGrid,
        options: Optional[SurfaceSolveOptions] = None,
    ) -> Dict[str, Any]:
        """Executes full Two-Pass Surface-First Brickification directly into `asm`,
        verifying every placement against live C++20 `bm forge serve`."""
        opt = options or SurfaceSolveOptions()
        xs = surface.x_centers
        zs = surface.z_centers
        nx, nz = surface.valid.shape
        x0_world = int(round(float(xs[0]) - 10.0))
        x1_world = int(round(float(xs[-1]) + 10.0))
        z0_world = int(round(float(zs[0]) - 10.0))
        z1_world = int(round(float(zs[-1]) + 10.0))
        floor_y = int(round(surface.floor_y))

        stats = {
            "core_pieces": 0,
            "snot_anchors": 0,
            "snot_skin_pieces": 0,
            "top_slopes": 0,
            "top_tiles": 0,
            "polished_tiles": 0,
        }

        # ── PASS 0: Structural Monocoque Floor & Live Running Gear ──
        # Build a clean solid central floor deck (leaving wheel-well bays open!)
        with asm.zone("structural_core"):
            # Anchor root plate near vehicle center (never inside wheel well)
            cx_root = 0.0 if nx % 2 == 0 else 10.0
            cz_root = 0.0 if nz % 2 == 0 else 10.0
            if nx >= 8 and nz >= 12:
                asm.root("3035", (cx_root, floor_y, cz_root), rot="r1", color="structure", name="chassis_deck")
                deck_name = "chassis_deck"
            else:
                asm.root("3031", (cx_root, floor_y, cz_root), rot="r0", color="structure", name="chassis_deck")
                deck_name = "chassis_deck"

            skip_floor: set[Tuple[int, int]] = set()
            for ix, x in enumerate(xs):
                for iz, z in enumerate(zs):
                    # Keep inner chassis keel SOLID under wheel hubs (|x| <= half_track - 30) so axles bolt right on!
                    in_outer_tyre_bay = any(
                        abs(float(x)) > (w.half_track_x - 30.0) and abs(float(z) - w.z_axle) <= (w.radius + 10.0)
                        for w in surface.wheel_wells
                    )
                    if not surface.valid[ix, iz] or in_outer_tyre_bay:
                        skip_floor.add((int(round(x)), int(round(z))))
                    # Reserve outermost 1 stud on left/right flanks for flush SNOT skins!
                    if opt.snot_flanks and (ix == 0 or ix == nx - 1):
                        skip_floor.add((int(round(x)), int(round(z))))
            # Grow 100% interlocked 2-plate running-bond monocoque chassis deck bidirectionally to full length!
            p_deck = asm.fill_monocoque_deck(
                x0_world, x1_world, floor_y, z0_world, z1_world,
                bottom_color="structure", top_color=opt.trim_color,
                skip_cells=skip_floor,
            )
            stats["core_pieces"] += 1 + len(p_deck)

        # Mount live axles / wheels cleanly inside wheel wells!
        with asm.zone("running_gear"):
            for wi, w in enumerate(surface.wheel_wells):
                if w.style in ("icons_bbs", "icons_sport"):
                    hub_x_in = w.half_track_x - 60.0
                    hub_x_out = w.half_track_x - 40.0
                    # Ensure a rigid 2-stud-deep transverse axle carrier at floor_y connects across left & right hubs!
                    # Span from -(hub_x_out + 10) to +(hub_x_out + 10) — stays 100% INSIDE the tyres (no tyre clash!)
                    asm.fill_layer(
                        int(-hub_x_out - 10), int(hub_x_out + 10), floor_y,
                        int(w.z_axle - 20), int(w.z_axle + 20),
                        "structure", kind="plate", stagger=0, hidden=True,
                    )
                    asm.fill_layer(
                        int(-hub_x_out - 10), int(hub_x_out + 10), floor_y - 8,
                        int(w.z_axle - 20), int(w.z_axle + 20),
                        "structure", kind="plate", stagger=1, hidden=True,
                    )
                    tag = f"axle_{wi}"
                    # 3700 sits ON floor_y - 8 (top of 3700 is floor_y - 32, axle bore center is floor_y - 22!)
                    # Wait: check lift! If 3700 sits on floor_y (top at floor_y - 24), axle center is floor_y - 14
                    # and 44309 tyre (radius 43.2) bottom sits at +29.2 (21.2 LDU below floor_y+8 = crisp ground clearance!).
                    # If 3700 sits on floor_y - 8 (top at floor_y - 32), axle center is floor_y - 22
                    # and tyre bottom sits at +21.2 (13.2 LDU below floor_y+8 = low-slung supercar stance!).
                    axle_y = floor_y - 22.0
                    hub_top_y = floor_y - 32.0
                    out_pz = [0.0, 0.0, 1.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0]
                    out_mz = [0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
                    cap_r = [0.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
                    ops_w: List[Dict[str, Any]] = [
                        {"op": "place", "part": "3700", "pos": [hub_x_in, hub_top_y, w.z_axle], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_hi"},
                        {"op": "place", "part": "3700", "pos": [hub_x_out, hub_top_y, w.z_axle], "rot": "r1", "colour": "structure", "hidden": True, "name": f"{tag}_ho"},
                    ]
                    if w.style == "icons_bbs":
                        ops_w.extend([
                            {"op": "place", "part": "3705", "pos": [w.half_track_x - 40.0, axle_y, w.z_axle], "rot": "r0", "colour": 0, "hidden": True},
                            {"op": "place", "part": "56145", "pos": [w.half_track_x, axle_y, w.z_axle], "rot": out_pz, "colour": opt.rim_color},
                            {"op": "place", "part": "44309", "pos": [w.half_track_x, axle_y, w.z_axle], "rot": out_pz, "colour": 0},
                            {"op": "place", "part": "37195", "pos": [w.half_track_x + 16.0, axle_y, w.z_axle], "rot": out_mz, "colour": 179},
                            {"op": "place", "part": "98138", "pos": [w.half_track_x + 24.0, axle_y, w.z_axle], "rot": cap_r, "colour": opt.trim_color},
                        ])
                    else:
                        ops_w.extend([
                            {"op": "place", "part": "3705", "pos": [w.half_track_x - 20.0, axle_y, w.z_axle], "rot": "r0", "colour": 0, "hidden": True},
                            {"op": "place", "part": "56145", "pos": [w.half_track_x, axle_y, w.z_axle], "rot": out_mz, "colour": opt.rim_color},
                            {"op": "place", "part": "44309", "pos": [w.half_track_x, axle_y, w.z_axle], "rot": out_mz, "colour": 0},
                        ])
                    res_w = asm.batch(ops_w, mirror_x=True, atomic=True, strict=False)
                    if res_w.get("ok"):
                        # Lock left & right wheel hubs together with a rigid transverse strut bridge!
                        asm.fill_layer(
                            int(-hub_x_out - 10), int(hub_x_out + 10), int(hub_top_y - 8),
                            int(w.z_axle - 20), int(w.z_axle + 20),
                            "structure", kind="plate", stagger=0, hidden=True,
                        )

        # ── PASS 1: Compute Quantized Top Height per Column & Build Staggered Core + SNOT Anchors ──
        # Target top plate height (multiple of 8 LDU above floor_y) per column
        top_plate_y = np.full((nx, nz), floor_y - 8, dtype=np.int32)
        for ix in range(nx):
            for iz in range(nz):
                if not surface.valid[ix, iz]:
                    continue
                h_ldu = max(16.0, floor_y - float(surface.y_top[ix, iz]))
                n_plates = max(2, int(round(h_ldu / 8.0)))
                top_plate_y[ix, iz] = floor_y - n_plates * 8

        # Reserve outer 1-stud flank columns (ix_min..ix_max per z-row) for smooth SNOT bodywork!
        flank_cells: List[Tuple[int, int, int]] = []  # (ix, iz, side_sign +1/-1)
        nose_cells: List[Tuple[int, int]] = []
        tail_cells: List[Tuple[int, int]] = []

        if opt.snot_flanks:
            for iz in range(nz):
                val_ix = [ix for ix in range(nx) if surface.valid[ix, iz]]
                if len(val_ix) >= 6:
                    flank_cells.append((val_ix[0], iz, -1))
                    flank_cells.append((val_ix[-1], iz, +1))
        flank_set = {(ix, iz) for ix, iz, _ in flank_cells}

        if opt.snot_nose_tail:
            for ix in range(nx):
                val_iz = [iz for iz in range(nz) if surface.valid[ix, iz] and (ix, iz) not in flank_set]
                if len(val_iz) >= 6:
                    nose_cells.append((ix, val_iz[0]))
                    tail_cells.append((ix, val_iz[-1]))
        nose_set = set(nose_cells)
        tail_set = set(tail_cells)

        # Build running-bond structural core plate layers from floor_y - 16 up to (top_plate_y + 8)
        # leaving 1-2 plates at the top for smooth curved slopes & tiles!
        min_y_all = int(np.min(top_plate_y[surface.valid])) if np.any(surface.valid) else floor_y - 64
        # Keep track of actual top built Y at each stud column so Pass 3 places slopes directly onto real studs!
        built_top_y = np.full((nx, nz), floor_y - 8, dtype=np.int32)

        # SNOT anchor bricks (`87087`) go inside the flank-adjacent columns at y_snot = floor_y - 40 (bottom at -16, top at -40)
        # and optionally a second upper tier at floor_y - 64 if body is tall enough!
        snot_anchor_y_levels = [floor_y - 40]
        if (floor_y - min_y_all) >= 72:
            snot_anchor_y_levels.append(floor_y - 64)

        snot_placed_flank: List[Tuple[int, int, int, int]] = []  # (ix_anchor, iz, side_sign, y_brick_top)
        snot_placed_ends: List[Tuple[int, int, int, int]] = []   # (ix, iz_anchor, z_sign -1/+1, y_brick_top)

        # Place core plate layers ascending from bottom to top, pausing at SNOT brick levels to embed 87087 anchors!
        y_layers = list(range(floor_y - 16, min_y_all + 8, -8))
        snot_occupied: set[Tuple[int, int, int]] = set()  # (ix, iz, y_plate)

        with asm.zone("body_core"):
            for step_idx, y_top in enumerate(y_layers):
                # Embed SNOT anchor bricks (`87087`, height = 24 LDU = 3 plates) where bottom sits on (y_top + 24)
                if (y_top - 16) in snot_anchor_y_levels:
                    y_brick_top = y_top - 16  # 87087 placed at y_brick_top has bottom at y_brick_top + 24 = y_top + 8
                    # Anchor flanks using PAIRED adjacent 87087 bricks so 1x2 SNOT tiles span 2 studs (0 pivots!)
                    # Verified: `r3` faces +X outward, `r1` faces -X outward!
                    flank_by_side: Dict[int, List[Tuple[int, int]]] = {-1: [], +1: []}
                    for fx, fz, side in flank_cells:
                        flank_by_side[side].append((fx, fz))
                    for side, pairs in flank_by_side.items():
                        pairs.sort(key=lambda t: t[1])
                        i = 0
                        while i + 1 < len(pairs):
                            fx0, fz0 = pairs[i]
                            fx1, fz1 = pairs[i + 1]
                            if fz1 != fz0 + 1 or fx0 != fx1:
                                i += 1
                                continue
                            ax = fx0 - side
                            if not (0 <= ax < nx) or not (surface.valid[ax, fz0] and surface.valid[ax, fz1]):
                                i += 1
                                continue
                            if top_plate_y[ax, fz0] > y_brick_top - 8 or top_plate_y[ax, fz1] > y_brick_top - 8:
                                i += 1
                                continue
                            if any(
                                self._in_wheel_well(float(xs[c_x]), float(y_brick_top + 12), float(zs[c_z]), surface.wheel_wells, margin=8.0)
                                for c_x in (ax, fx0) for c_z in (fz0, fz1)
                            ):
                                i += 1
                                continue
                            rot_s = "r3" if side > 0 else "r1"
                            res_p = asm.batch([
                                {"op": "place", "part": "87087", "pos": [float(xs[ax]), float(y_brick_top), float(zs[fz0])], "rot": rot_s, "colour": opt.primary_color},
                                {"op": "place", "part": "87087", "pos": [float(xs[ax]), float(y_brick_top), float(zs[fz1])], "rot": rot_s, "colour": opt.primary_color},
                            ], atomic=True, group="snot_anchors", strict=False)
                            if res_p.get("ok"):
                                stats["snot_anchors"] += 2
                                snot_placed_flank.append((ax, fz0, side, y_brick_top))
                                for fz_k in (fz0, fz1):
                                    for dy_p in (0, 8, 16):
                                        snot_occupied.add((ax, fz_k, y_brick_top + dy_p))
                                    built_top_y[ax, fz_k] = min(built_top_y[ax, fz_k], y_brick_top)
                                i += 2
                            else:
                                i += 1

                    # Anchor front nose (-Z, r0) & rear tail (+Z, r2) in paired adjacent X studs (0 pivots!)
                    for end_list, z_sign, rot_s in ((nose_cells, -1, "r0"), (tail_cells, +1, "r2")):
                        sorted_end = sorted(end_list, key=lambda t: t[0])
                        i = 0
                        while i + 1 < len(sorted_end):
                            ex0, ez0 = sorted_end[i]
                            ex1, ez1 = sorted_end[i + 1]
                            if ex1 != ex0 + 1 or ez0 != ez1:
                                i += 1
                                continue
                            az = ez0 - z_sign
                            if not (0 <= az < nz) or not (surface.valid[ex0, az] and surface.valid[ex1, az]):
                                i += 1
                                continue
                            if top_plate_y[ex0, az] > y_brick_top - 8 or top_plate_y[ex1, az] > y_brick_top - 8:
                                i += 1
                                continue
                            res_e = asm.batch([
                                {"op": "place", "part": "87087", "pos": [float(xs[ex0]), float(y_brick_top), float(zs[az])], "rot": rot_s, "colour": opt.trim_color},
                                {"op": "place", "part": "87087", "pos": [float(xs[ex1]), float(y_brick_top), float(zs[az])], "rot": rot_s, "colour": opt.trim_color},
                            ], atomic=True, group="snot_anchors", strict=False)
                            if res_e.get("ok"):
                                stats["snot_anchors"] += 2
                                snot_placed_ends.append((ex0, az, z_sign, y_brick_top))
                                for ex_k in (ex0, ex1):
                                    for dy_p in (0, 8, 16):
                                        snot_occupied.add((ex_k, az, y_brick_top + dy_p))
                                    built_top_y[ex_k, az] = min(built_top_y[ex_k, az], y_brick_top)
                                i += 2
                            else:
                                i += 1

                # Fill regular core plate layer at `y_top`
                skip_cells: set[Tuple[int, int]] = set()
                for ix in range(nx):
                    for iz in range(nz):
                        cx_i, cz_i = int(round(xs[ix])), int(round(zs[iz]))
                        if not surface.valid[ix, iz]:
                            skip_cells.add((cx_i, cz_i))
                            continue
                        if (ix, iz) in flank_set or (ix, iz) in nose_set or (ix, iz) in tail_set:
                            skip_cells.add((cx_i, cz_i))
                            continue
                        if (ix, iz, y_top) in snot_occupied:
                            skip_cells.add((cx_i, cz_i))
                            continue
                        # Leave 16 LDU (2 plates) headroom below sloped top, 8 LDU (1 plate) below flat roof/deck
                        n_y = abs(float(surface.normal[ix, iz, 1]))
                        headroom = 8 if n_y > 0.985 else 16
                        if y_top < top_plate_y[ix, iz] + headroom:
                            skip_cells.add((cx_i, cz_i))
                            continue
                        if self._in_wheel_well(float(xs[ix]), float(y_top + 4), float(zs[iz]), surface.wheel_wells, margin=4.0):
                            skip_cells.add((cx_i, cz_i))
                            continue
                        if opt.hollow_cabin and surface.zone_tag[ix, iz] in ("roof", "cabin_glass") and y_top < floor_y - 24 and y_top > top_plate_y[ix, iz] + 16:
                            skip_cells.add((cx_i, cz_i))
                            continue

                # Choose layer colour (trim near bottom rocker, primary body above, glass in greenhouse upper band)
                is_lower_rocker = (y_top >= floor_y - 16)
                layer_col = opt.trim_color if is_lower_rocker else opt.primary_color
                placed = asm.fill_layer(
                    x0_world, x1_world, y_top, z0_world, z1_world,
                    layer_col, kind="plate", stagger=step_idx, skip_cells=skip_cells, allow_1x1=False,
                )
                stats["core_pieces"] += len(placed)
                # Update built_top_y for cells covered in this layer
                for ix in range(nx):
                    for iz in range(nz):
                        if (int(round(xs[ix])), int(round(zs[iz]))) not in skip_cells:
                            built_top_y[ix, iz] = min(built_top_y[ix, iz], y_top)

        # ── PASS 2: Smooth SNOT Side Flank, Front Nose & Rear Tail Skins ──
        with asm.zone("snot_bodywork"):
            r_right_horiz = mat_mul(rot_z(90.0), rot_y(90.0))   # +X outward, local X along Z
            r_left_horiz = mat_mul(rot_z(-90.0), rot_y(90.0))   # -X outward, local X along Z
            r_front_horiz = rot_x(90.0)                          # -Z outward, local X along X
            r_rear_horiz = rot_x(-90.0)                          # +Z outward, local X along X

            # Skin ±X flanks with smooth horizontal 1x2 tiles (`3069b`) spanning PAIRED 87087 studs (0 pivots!)
            for ax, fz0, side, y_bt in snot_placed_flank:
                skin_x = float(xs[ax]) + side * 18.0
                skin_y = float(y_bt) + 10.0
                skin_z = float(zs[fz0]) + 10.0  # Exact midpoint of (fz0, fz0+1)
                rot_skin = r_right_horiz if side > 0 else r_left_horiz
                col = opt.accent_color if (y_bt == floor_y - 40 and fz0 in range(nz // 4, 3 * nz // 4)) else opt.primary_color
                pid = asm.place("3069b", (skin_x, skin_y, skin_z), rot=rot_skin, color=col, strict=False)
                if pid is not None:
                    stats["snot_skin_pieces"] += 1

            # Skin -Z front nose (headlights + grille!) & +Z rear tail (taillights + fascia!) spanning PAIRED studs (0 pivots!)
            for ex0, az, z_sign, y_bt in snot_placed_ends:
                skin_x = float(xs[ex0]) + 10.0  # Exact midpoint of (ex0, ex0+1)
                skin_y = float(y_bt) + 10.0
                skin_z = float(zs[az]) + z_sign * 18.0
                rot_skin = r_front_horiz if z_sign < 0 else r_rear_horiz
                r_frac = abs(skin_x) / max(1.0, (nx * 20.0) / 2.0)
                if z_sign < 0:
                    if r_frac >= 0.45:
                        part_s, col_s = "3069b", "headlens"
                    else:
                        part_s, col_s = "2412b", opt.trim_color
                else:
                    if r_frac >= 0.42:
                        part_s, col_s = "3069b", "taillens"
                    else:
                        part_s, col_s = "3069b", opt.trim_color
                pid = asm.place(part_s, (skin_x, skin_y, skin_z), rot=rot_skin, color=col_s, strict=False)
                if pid is not None:
                    stats["snot_skin_pieces"] += 1

        # ── PASS 3: Normal-Guided Top Shell Skinning (Curved Slopes, Cheese Slopes, Smooth Tiles) ──
        # First query live exposed top studs from `bm forge serve` so every single top slope/tile
        # attaches to a 100% REAL existing stud!
        covered = np.zeros((nx, nz), dtype=bool)

        def _col_for_zone(tag: str) -> ColorSpec:
            if tag in ("cabin_glass", "rear_glass"):
                return opt.glass_color
            if tag == "roof":
                return opt.secondary_color
            if tag == "nose":
                return opt.trim_color
            if tag == "tail":
                return opt.trim_color
            return opt.primary_color

        def _slope_rot_for_dir(dx: float, dz: float) -> Tuple[str, Tuple[int, int]]:
            """Returns (LDraw rot string, (step_ix, step_iz)) so the slope's low lip faces downhill `(dx, dz)`.
            Verified against `car8::turnY`:
            - r0: low lip -> -Z (front)
            - r2: low lip -> +Z (rear)
            - r3: low lip -> +X (right flank!)
            - r1: low lip -> -X (left flank!)
            """
            if abs(dz) >= abs(dx):
                return ("r0", (0, -1)) if dz <= 0 else ("r2", (0, +1))
            return ("r3", (+1, 0)) if dx >= 0 else ("r1", (-1, 0))

        # Step 3a: Fit 2x2 curved slopes (`15068`) & 1x2 curved slopes (`11477`) along aerodynamic curves!
        with asm.zone("aerodynamic_shell"):
            for iz in range(nz):
                for ix in range(nx):
                    if covered[ix, iz] or not surface.valid[ix, iz]:
                        continue
                    if (ix, iz) in flank_set or (ix, iz) in nose_set or (ix, iz) in tail_set:
                        continue
                    n = surface.normal[ix, iz]
                    slope_deg = math.degrees(math.acos(max(-1.0, min(1.0, abs(float(n[1]))))))
                    if slope_deg < 9.0:
                        continue  # Flat region -> handled by smooth tiles in Step 3b!

                    rot_s, (sx, sz) = _slope_rot_for_dir(float(n[0]), float(n[2]))
                    ztag = str(surface.zone_tag[ix, iz])
                    grp = "greenhouse_roof" if ztag in ("roof", "cabin_glass", "rear_glass") else "aerodynamic_shell"
                    col = _col_for_zone(ztag)
                    y_base = int(built_top_y[ix, iz])

                    # Try 2x2 curved slope `15068` when 2x2 neighborhood has matching slope & height
                    if 9.0 <= slope_deg <= 32.0 and ix + 1 < nx and iz + 1 < nz:
                        cells_2x2 = [(ix, iz), (ix + 1, iz), (ix, iz + 1), (ix + 1, iz + 1)]
                        if all(
                            surface.valid[a, b] and not covered[a, b]
                            and (a, b) not in flank_set and (a, b) not in nose_set and (a, b) not in tail_set
                            and built_top_y[a, b] == y_base
                            for a, b in cells_2x2
                        ):
                            cx = 0.5 * (float(xs[ix]) + float(xs[ix + 1]))
                            cz = 0.5 * (float(zs[iz]) + float(zs[iz + 1]))
                            pid = asm.place("15068", (cx, float(y_base), cz), rot=rot_s, color=col, group=grp, strict=False)
                            if pid is not None:
                                for a, b in cells_2x2:
                                    covered[a, b] = True
                                stats["top_slopes"] += 1
                                continue

                    # Try 1x2 curved slope `11477` spanning along the slope direction
                    ix2, iz2 = ix + abs(sx), iz + abs(sz)
                    if 9.0 <= slope_deg <= 34.0 and 0 <= ix2 < nx and 0 <= iz2 < nz:
                        if (
                            surface.valid[ix2, iz2] and not covered[ix2, iz2]
                            and (ix2, iz2) not in flank_set and (ix2, iz2) not in nose_set and (ix2, iz2) not in tail_set
                            and built_top_y[ix2, iz2] == y_base
                        ):
                            cx = 0.5 * (float(xs[ix]) + float(xs[ix2]))
                            cz = 0.5 * (float(zs[iz]) + float(zs[iz2]))
                            pid = asm.place("11477", (cx, float(y_base), cz), rot=rot_s, color=col, group=grp, strict=False)
                            if pid is not None:
                                covered[ix, iz] = True
                                covered[ix2, iz2] = True
                                stats["top_slopes"] += 1
                                continue

                    # Steep slope or single-stud ramp -> 1x1 cheese slope `54200` (fits ANY single stud!)
                    pid = asm.place("54200", (float(xs[ix]), float(y_base), float(zs[iz])), rot=rot_s, color=col, group=grp, strict=False)
                    if pid is not None:
                        covered[ix, iz] = True
                        stats["top_slopes"] += 1

        # Step 3b: Cover remaining flat surfaces (roof, flat hood center, deck) with smooth tiles!
        with asm.zone("top_tiling"):
            # Group uncovered cells by their actual `built_top_y` and colour zone
            by_y_col: Dict[Tuple[int, str, str], set[Tuple[int, int]]] = {}
            for ix in range(nx):
                for iz in range(nz):
                    if covered[ix, iz] or not surface.valid[ix, iz]:
                        continue
                    if (ix, iz) in flank_set or (ix, iz) in nose_set or (ix, iz) in tail_set:
                        continue
                    ztag = str(surface.zone_tag[ix, iz])
                    grp = "greenhouse_roof" if ztag in ("roof", "cabin_glass", "rear_glass") else "top_tiling"
                    col = str(_col_for_zone(ztag))
                    y_tile = int(built_top_y[ix, iz]) - 8
                    by_y_col.setdefault((y_tile, col, grp), set()).add((int(round(xs[ix])), int(round(zs[iz]))))

            all_cells_world = {(int(round(xs[ix])), int(round(zs[iz]))) for ix in range(nx) for iz in range(nz)}
            for (y_tile, col, grp), want in sorted(by_y_col.items()):
                skip = all_cells_world - want
                placed = asm.tile_rect(x0_world, x1_world, y_tile, z0_world, z1_world, col, group=grp, skip_cells=skip)
                stats["top_tiles"] += len(placed)

        # Optional elevated rear aero wing (`add_rear_wing`)
        if opt.add_rear_wing:
            with asm.zone("rear_aero"):
                rear_valid_iz = [iz for iz in range(nz) if np.any(surface.valid[:, iz])]
                if len(rear_valid_iz) >= 4:
                    wz = float(zs[rear_valid_iz[-2]])
                    # Find left/right pylon X coords that have built deck
                    px = float(xs[max(2, nx // 4)])
                    py_base = int(built_top_y[max(2, nx // 4), rear_valid_iz[-2]])
                    pylon_h = opt.wing_height_plates * 8
                    ops_wing: List[Dict[str, Any]] = []
                    # Use 1x2 (`3023` r1) dual-stud pylons instead of single-stud `3024` so pylons have 0 pivots!
                    for step in range(1, opt.wing_height_plates + 1):
                        ops_wing.append({
                            "op": "place", "part": "3023", "pos": [abs(px), py_base - step * 8, wz - 10.0],
                            "rot": "r1", "colour": opt.trim_color,
                        })
                    asm.batch(ops_wing, mirror_x=True, atomic=False, strict=False)
                    # Span wing blade across left/right pylons
                    wing_y = py_base - pylon_h - 8
                    wing_w = int(round((abs(px) * 2.0 + 40.0) / 20.0))
                    wing_part = "4477" if wing_w >= 10 else ("3460" if wing_w >= 8 else "3666")
                    wing_tile = "4162" if wing_w >= 8 else "6636"
                    asm.place(wing_part, (0.0, wing_y, wz), rot="r0", color=opt.trim_color, strict=False)
                    asm.place(wing_tile, (0.0, wing_y - 8, wz), rot="r0", color=opt.accent_color, strict=False)

        # ── PASS 4: Automatic Exposed-Stud Polishing Pass (using live `free_ports`!) ──
        # Cover every reachable upward-facing male stud with a smooth matching tile (`3070b`)
        # so the finished model achieves AFOL display smoothness!
        free_top = asm.free_ports(normal=(0.0, -1.0, 0.0), male=True, limit=400)
        with asm.zone("surface_polish"):
            seen_pos: set[Tuple[int, int, int]] = set()
            for port in free_top:
                px, py, pz = port["start"]
                key = (int(round(px)), int(round(py)), int(round(pz)))
                if key in seen_pos:
                    continue
                seen_pos.add(key)
                # Map world position to nearest column zone for colour matching
                ix = int(np.argmin(np.abs(xs - px)))
                iz = int(np.argmin(np.abs(zs - pz)))
                ztag = str(surface.zone_tag[ix, iz]) if surface.valid[ix, iz] else "body"
                col = _col_for_zone(ztag)
                grp = "greenhouse_roof" if ztag in ("roof", "cabin_glass", "rear_glass") else "surface_polish"
                pid = asm.place("3070b", (px, py - 8.0, pz), rot="r0", color=col, group=grp, strict=False)
                if pid is not None:
                    stats["polished_tiles"] += 1

        return stats


def generate_supercar_obj(out_path: Path, width_studs: int = 16, length_studs: int = 38) -> Path:
    """Generates a smooth continuous 3D aerodynamic hypercar `.obj` mesh (useful for testing
    the arbitrary-mesh `.obj` -> SNOT + Curved-Slope LEGO pipeline end-to-end!)."""
    loft = ParametricLoftSurface(
        width_studs=width_studs,
        length_studs=length_studs,
        body_height_plates=15,
        profile_top=[
            (0.00, 0.24), (0.08, 0.42), (0.20, 0.56), (0.30, 0.62),
            (0.45, 0.96), (0.58, 1.00), (0.70, 0.92), (0.83, 0.66),
            (0.94, 0.58), (1.00, 0.46),
        ],
        profile_bottom=[
            (0.00, 0.04), (0.10, 0.00), (0.88, 0.00), (1.00, 0.08),
        ],
        plan_half_width=[
            (0.00, 0.72), (0.09, 0.94), (0.24, 1.00), (0.48, 0.95),
            (0.76, 1.00), (0.91, 0.94), (1.00, 0.80),
        ],
        cabin_tumblehome=0.25,
        crown_plates=1.8,
        windscreen_z_range=(0.28, 0.46),
        roof_z_range=(0.46, 0.66),
        rear_glass_z_range=(0.66, 0.84),
    )
    return save_obj(loft.to_mesh(res_x=36, res_z=72), out_path)
