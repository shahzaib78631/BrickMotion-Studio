"""Canonical 3D DesignTarget, Multi-View Feature Maps, Mesh/Image Ingestion & Sculptural Mesh Synthesis.

Coordinate Convention (Native LDraw Y-Down):
  - X: right (+X) / left (-X), symmetric across X = 0
  - Y: down (+Y) / up (-Y), with Y = 0.0 as the GROUND PLANE (parts live in Y <= 0)
  - Z: rear (+Z) / front (-Z)
  - 1 stud = 20 LDU, 1 plate = 8 LDU, 1 brick = 24 LDU.

A `DesignTarget` is 100% domain-general: it can come from:
  1. A 3D mesh file (.obj, .stl, .glb) — including output from Tripo / Meshy / Hunyuan3D
  2. A reference LDraw / Studio model (.io, .ldr, .mpd) for held-out benchmarks
  3. A text prompt and/or reference image planned by our VLM and synthesized into a
     crisp, subject-specific 3D triangle mesh + semantic zones + voids + SurfaceRegions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import struct
import time
from typing import Any
import urllib.request

import cv2
import numpy as np
from PIL import Image

from booklet_mpd.solver.render import rasterize
from brickgen.part_search import view_axes

from .catalog import LDRAW_RGB, PartCatalog, nearest_ldraw_color, resolve_color


@dataclass(frozen=True)
class VoidBox:
    """Explicit negative-space or clearance volume (cockpit interior, wheel sweep, recessed intake, archway)."""
    name: str
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]
    kind: str = "interior"  # "interior", "wheel", "recess", "opening"

    def contains_point(self, pt: np.ndarray, margin: float = 0.0) -> bool:
        return bool(
            (pt[0] >= self.lo[0] - margin) and (pt[0] <= self.hi[0] + margin)
            and (pt[1] >= self.lo[1] - margin) and (pt[1] <= self.hi[1] + margin)
            and (pt[2] >= self.lo[2] - margin) and (pt[2] <= self.hi[2] + margin)
        )

    def intersects_bbox(self, box: np.ndarray, margin: float = 0.0) -> bool:
        return bool(
            box[3] > self.lo[0] + margin and box[0] < self.hi[0] - margin
            and box[4] > self.lo[1] + margin and box[1] < self.hi[1] - margin
            and box[5] > self.lo[2] + margin and box[2] < self.hi[2] - margin
        )


@dataclass
class SurfaceRegion:
    """A coherent exterior design region with explicit surface orientation, craft constraints, and neighbor roles."""
    name: str
    orientation: str  # "up", "front", "rear", "left", "right", "angled", "hero"
    bounds_lo: tuple[float, float, float]
    bounds_hi: tuple[float, float, float]
    priority: int = 10
    symmetric: bool = True
    smooth: bool = True
    recess_ldu: float = 0.0
    color_role: str = "primary"
    secondary_role: str | None = None
    motif_role: str | None = None
    pinned: bool = False
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class OrthoMap:
    """2-LDU orthographic projection buffer of the 3D target from one canonical view."""
    view: str
    axes: np.ndarray          # (3, 3): rows = [u_axis, v_axis, depth_axis]
    origin: np.ndarray        # (2,): world (u, v) of pixel (0, 0)
    cell: float               # LDU per pixel
    mask: np.ndarray          # (H, W) bool
    depth: np.ndarray         # (H, W) float64 (smaller = closer to camera)
    tri_ids: np.ndarray       # (H, W) int32 (-1 where empty)
    color_map: np.ndarray     # (H, W) int32 LDraw color code
    zone_map: np.ndarray      # (H, W) int32 zone index


@dataclass
class DesignTarget:
    """Canonical domain-general 3D target feeding Skeleton -> SurfaceSolver -> Critic."""
    title: str
    prompt: str
    domain: str
    symmetric_x: bool
    palette: dict[str, int]
    bbox_lo: np.ndarray
    bbox_hi: np.ndarray
    triangles: np.ndarray          # (N, 3, 3) float64 in LDraw Y-down
    tri_normals: np.ndarray        # (N, 3) float64 outward unit normals
    tri_colors: np.ndarray         # (N,) int32 LDraw color codes
    tri_zones: np.ndarray          # (N,) int32 semantic zone indices
    zone_names: list[str]
    voids: list[VoidBox] = field(default_factory=list)
    regions: list[SurfaceRegion] = field(default_factory=list)
    views: dict[str, OrthoMap] = field(default_factory=dict)
    design_spec: dict[str, Any] = field(default_factory=dict)
    reference_image: Path | None = None

    def color(self, role: str, fallback: int = 71) -> int:
        val = self.palette.get(role)
        if val is None:
            return fallback
        return resolve_color(val)

    def build_views(self, cell: float = 2.0, view_names: tuple[str, ...] = ("front", "rear", "left", "right", "top")) -> None:
        """Rasterize 6-view orthographic depth, triangle ID, color, and zone buffers."""
        self.views = {}
        if not len(self.triangles):
            return
        for name in view_names:
            axes = view_axes(name)
            proj = self.triangles @ axes.T
            lo = np.floor(proj[:, :, :2].min(axis=(0, 1)) / cell) * cell - 2.0 * cell
            hi = np.ceil(proj[:, :, :2].max(axis=(0, 1)) / cell) * cell + 2.0 * cell
            w = int(round((hi[0] - lo[0]) / cell)) + 1
            h = int(round((hi[1] - lo[1]) / cell)) + 1
            # Clamp extreme dimensions cleanly
            if w * h > 160_000:
                scale = math.sqrt((w * h) / 140_000.0)
                c_eff = cell * scale
                lo = np.floor(proj[:, :, :2].min(axis=(0, 1)) / c_eff) * c_eff - 2.0 * c_eff
                hi = np.ceil(proj[:, :, :2].max(axis=(0, 1)) / c_eff) * c_eff + 2.0 * c_eff
                w = int(round((hi[0] - lo[0]) / c_eff)) + 1
                h = int(round((hi[1] - lo[1]) / c_eff)) + 1
            else:
                c_eff = cell
            proj_px = proj.copy()
            proj_px[:, :, :2] = (proj_px[:, :, :2] - lo) / c_eff
            ids = np.arange(len(self.triangles), dtype=np.int32)
            depth, owners = rasterize(proj_px, ids, (h, w))
            mask = np.isfinite(depth)
            cmap = np.full((h, w), -1, dtype=np.int32)
            zmap = np.full((h, w), -1, dtype=np.int32)
            if mask.any():
                valid_owners = owners[mask]
                cmap[mask] = self.tri_colors[valid_owners]
                zmap[mask] = self.tri_zones[valid_owners]
            self.views[name] = OrthoMap(
                view=name,
                axes=axes,
                origin=lo,
                cell=c_eff,
                mask=mask,
                depth=depth,
                tri_ids=owners,
                color_map=cmap,
                zone_map=zmap,
            )

    def render_target_preview(self, out_path: Path, size: int = 320) -> Path:
        """Render a clean 4-panel shaded orthographic preview of the 3D DesignTarget (Front, Side, Rear, Top)."""
        if not self.views:
            self.build_views()
        panels = []
        light = np.array([0.35, -0.75, -0.55], dtype=np.float64)
        light /= np.linalg.norm(light)
        for vname, title in (("front", "Target Front"), ("left", "Target Side"), ("rear", "Target Rear"), ("top", "Target Top")):
            om = self.views.get(vname)
            canvas = np.full((size, size, 3), 245, dtype=np.uint8)
            if om is not None and om.mask.any():
                h, w = om.mask.shape
                img = np.full((h, w, 3), 245, dtype=np.uint8)
                ys, xs = np.where(om.mask)
                tids = om.tri_ids[ys, xs]
                norms = self.tri_normals[tids]
                shade = np.clip(0.45 + 0.55 * np.abs(norms @ light), 0.35, 1.0)
                cols = om.color_map[ys, xs]
                rgb = np.array([LDRAW_RGB.get(int(c), (160, 160, 160)) for c in cols], dtype=np.float64)
                img[ys, xs] = np.clip(rgb * shade[:, None], 0, 255).astype(np.uint8)
                # Fit into square canvas preserving aspect ratio
                scale = min((size - 28) / max(w, 1), (size - 40) / max(h, 1))
                nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
                resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_NEAREST)
                ox = (size - nw) // 2
                oy = 24 + (size - 28 - nh) // 2
                canvas[oy : oy + nh, ox : ox + nw] = resized
            cv2.putText(canvas, title, (10, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 44, 52), 1, cv2.LINE_AA)
            panels.append(canvas)
        grid = np.vstack([np.hstack(panels[:2]), np.hstack(panels[2:])])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(grid).save(out_path)
        return out_path


# ---------------------------------------------------------------------------
# Pure-NumPy 3D Mesh Primitives & File Loaders (.obj, .stl, .glb)
# ---------------------------------------------------------------------------

def compute_triangle_normals(tris: np.ndarray) -> np.ndarray:
    if not len(tris):
        return np.empty((0, 3), dtype=np.float64)
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    n = np.cross(v1 - v0, v2 - v0)
    lens = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(lens, 1e-9)


def box_triangles(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> np.ndarray:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = np.array([
        [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
        [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ], dtype=np.float64)
    idx = np.array([
        [0, 2, 1], [0, 3, 2],  # -Z front
        [4, 5, 6], [4, 6, 7],  # +Z rear
        [0, 1, 5], [0, 5, 4],  # -Y top (up in LDraw)
        [3, 6, 2], [3, 7, 6],  # +Y bottom
        [0, 4, 7], [0, 7, 3],  # -X left
        [1, 2, 6], [1, 6, 5],  # +X right
    ], dtype=np.int32)
    return v[idx]


def loft_section_triangles(
    z_slices: list[float],
    half_widths: list[float],
    y_bottoms: list[float],
    y_tops: list[float],
    tumblehome: list[float] | None = None,
) -> np.ndarray:
    """Create a crisp watertight lofted 3D hull from longitudinal cross-section profiles in LDraw Y-down."""
    n = len(z_slices)
    assert n >= 2
    th = tumblehome if tumblehome is not None else [0.0] * n
    # Each slice has a 6-vertex closed cross-section loop:
    # 0: bottom-left, 1: belt-left, 2: top-left, 3: top-right, 4: belt-right, 5: bottom-right
    rings = []
    for z, hw, yb, yt, t in zip(z_slices, half_widths, y_bottoms, y_tops, th):
        ym = yb + 0.55 * (yt - yb)
        hw_top = max(hw - t, hw * 0.45)
        rings.append(np.array([
            [-hw, yb, z],
            [-hw, ym, z],
            [-hw_top, yt, z],
            [hw_top, yt, z],
            [hw, ym, z],
            [hw, yb, z],
        ], dtype=np.float64))
    tris = []
    k = 6
    for i in range(n - 1):
        r0, r1 = rings[i], rings[i + 1]
        for j in range(k):
            jn = (j + 1) % k
            tris.append([r0[j], r1[j], r1[jn]])
            tris.append([r0[j], r1[jn], r0[jn]])
    # Front & rear caps
    c0 = rings[0].mean(axis=0)
    c1 = rings[-1].mean(axis=0)
    for j in range(k):
        jn = (j + 1) % k
        tris.append([c0, rings[0][jn], rings[0][j]])
        tris.append([c1, rings[-1][j], rings[-1][jn]])
    return np.array(tris, dtype=np.float64)


def load_obj_mesh(path: Path) -> np.ndarray:
    verts: list[list[float]] = []
    tris: list[list[list[float]]] = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif line.startswith("f "):
            parts = line.split()[1:]
            idx = []
            for tok in parts:
                vi = int(tok.split("/")[0])
                idx.append(vi - 1 if vi > 0 else len(verts) + vi)
            for k in range(1, len(idx) - 1):
                tris.append([verts[idx[0]], verts[idx[k]], verts[idx[k + 1]]])
    return np.array(tris, dtype=np.float64) if tris else np.empty((0, 3, 3), dtype=np.float64)


def load_stl_mesh(path: Path) -> np.ndarray:
    data = path.read_bytes()
    if len(data) >= 84:
        tri_count = struct.unpack_from("<I", data, 80)[0]
        if 84 + tri_count * 50 == len(data):
            arr = np.frombuffer(
                data,
                dtype=np.dtype([("n", "<3f4"), ("v", "<(3,3)f4"), ("attr", "<u2")]),
                offset=84,
                count=tri_count,
            )
            return arr["v"].astype(np.float64)
    # ASCII STL fallback
    verts = []
    for line in data.decode("utf-8", errors="ignore").splitlines():
        s = line.strip()
        if s.startswith("vertex "):
            p = s.split()
            verts.append([float(p[1]), float(p[2]), float(p[3])])
    if len(verts) >= 3:
        n = (len(verts) // 3) * 3
        return np.array(verts[:n], dtype=np.float64).reshape(-1, 3, 3)
    return np.empty((0, 3, 3), dtype=np.float64)


def load_glb_mesh(path: Path) -> np.ndarray:
    """Minimal pure-NumPy GLB 2.0 triangle mesh loader (no trimesh dependency required)."""
    raw = path.read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise ValueError(f"Not a valid GLB file: {path}")
    json_len, json_type = struct.unpack_from("<II", raw, 12)
    if json_type != 0x4E4F534A:
        raise ValueError("Missing JSON chunk in GLB")
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
    bin_off = 20 + json_len
    bin_len, bin_type = struct.unpack_from("<II", raw, bin_off)
    if bin_type != 0x004E4942:
        raise ValueError("Missing BIN chunk in GLB")
    blob = raw[bin_off + 8 : bin_off + 8 + bin_len]

    comp_dtype = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    type_count = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}

    def read_accessor(acc_idx: int) -> np.ndarray:
        acc = gltf["accessors"][acc_idx]
        bv = gltf["bufferViews"][acc["bufferView"]]
        offset = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        count = acc["count"]
        dt = np.dtype(comp_dtype[acc["componentType"]])
        k = type_count[acc["type"]]
        stride = bv.get("byteStride", dt.itemsize * k)
        if stride == dt.itemsize * k:
            arr = np.frombuffer(blob, dtype=dt, count=count * k, offset=offset)
            return arr.reshape((count, k)) if k > 1 else arr
        out = np.empty((count, k), dtype=dt)
        for i in range(count):
            out[i] = np.frombuffer(blob, dtype=dt, count=k, offset=offset + i * stride)
        return out if k > 1 else out[:, 0]

    tris_list = []
    for mesh_obj in gltf.get("meshes", []):
        for prim in mesh_obj.get("primitives", []):
            if "POSITION" not in prim.get("attributes", {}):
                continue
            pos = read_accessor(prim["attributes"]["POSITION"]).astype(np.float64)
            if "indices" in prim:
                idx = read_accessor(prim["indices"]).astype(np.int64).ravel()
                n = (len(idx) // 3) * 3
                tris_list.append(pos[idx[:n]].reshape(-1, 3, 3))
            else:
                n = (len(pos) // 3) * 3
                tris_list.append(pos[:n].reshape(-1, 3, 3))
    return np.concatenate(tris_list, axis=0) if tris_list else np.empty((0, 3, 3), dtype=np.float64)


def load_mesh_any(path: Path) -> np.ndarray:
    ext = path.suffix.lower()
    if ext == ".obj":
        return load_obj_mesh(path)
    if ext == ".stl":
        return load_stl_mesh(path)
    if ext == ".glb":
        return load_glb_mesh(path)
    raise ValueError(f"Unsupported 3D mesh format: {ext}")


def normalize_mesh_to_ldraw(
    tris: np.ndarray,
    target_span_ldu: tuple[float | None, float | None, float | None] = (160.0, None, None),
    y_up_input: bool = True,
) -> np.ndarray:
    """Convert standard Y-up 3D mesh to centered, ground-aligned LDraw Y-down coordinates."""
    if not len(tris):
        return tris
    pts = tris.copy()
    if y_up_input:
        # Convert Y-up (+Y up) -> LDraw Y-down (-Y up), flipping winding cleanly
        pts[:, :, 1] = -pts[:, :, 1]
        pts = pts[:, [0, 2, 1], :]
    lo = pts.reshape(-1, 3).min(axis=0)
    hi = pts.reshape(-1, 3).max(axis=0)
    span = np.maximum(hi - lo, 1e-6)
    scales = [t / s for t, s in zip(target_span_ldu, span) if t is not None and t > 0]
    scale = min(scales) if scales else (160.0 / max(span[0], 1e-6))
    pts *= scale
    lo = pts.reshape(-1, 3).min(axis=0)
    hi = pts.reshape(-1, 3).max(axis=0)
    # Center X & Z around 0; place bottom (max Y in Y-down) flush on Y = 0
    shift = np.array([-0.5 * (lo[0] + hi[0]), -hi[1], -0.5 * (lo[2] + hi[2])], dtype=np.float64)
    pts += shift
    return pts


# ---------------------------------------------------------------------------
# Reference Image Color Palette & Silhouette Extractor (Local OpenCV/PIL)
# ---------------------------------------------------------------------------

def analyze_reference_image(image_path: Path) -> dict[str, Any]:
    """Extract crisp dominant LEGO colors and foreground aspect ratio from a reference photo."""
    im = Image.open(image_path).convert("RGB")
    im.thumbnail((256, 256))
    arr = np.asarray(im, dtype=np.float32)
    h, w, _ = arr.shape
    # Estimate background color from image border pixels
    border = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0)
    bg = np.median(border, axis=0)
    dist = np.linalg.norm(arr - bg[None, None, :], axis=2)
    fg_mask = dist > max(18.0, float(np.percentile(dist, 35)))
    if fg_mask.sum() < 40:
        fg_mask = np.ones((h, w), dtype=bool)
    ys, xs = np.where(fg_mask)
    aspect = float((xs.max() - xs.min() + 1) / max(ys.max() - ys.min() + 1, 1))
    fg_pixels = arr[fg_mask]

    # Quantize foreground pixels via 5-cluster k-means (OpenCV)
    k = min(5, max(2, len(fg_pixels) // 50))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(
        fg_pixels.astype(np.float32), k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
    )
    counts = np.bincount(labels.ravel(), minlength=k)
    order = np.argsort(-counts)

    # Separate saturated chromatic colors from neutrals (black/gray/white)
    chromatic: list[tuple[int, float]] = []
    neutrals: list[tuple[int, float]] = []
    for idx in order:
        rgb = tuple(float(c) for c in centers[idx])
        frac = float(counts[idx]) / max(len(fg_pixels), 1)
        sat = max(rgb) - min(rgb)
        c_code = nearest_ldraw_color(rgb)
        if sat > 32.0:
            chromatic.append((c_code, frac))
        else:
            neutrals.append((c_code, frac))

    if chromatic and chromatic[0][1] >= 0.10:
        primary = chromatic[0][0]
        secondary = neutrals[0][0] if neutrals else 0
        accent = chromatic[1][0] if len(chromatic) > 1 else (0 if primary != 0 else 4)
    else:
        primary = neutrals[0][0] if neutrals else 15
        secondary = neutrals[1][0] if len(neutrals) > 1 else (0 if primary != 0 else 72)
        accent = chromatic[0][0] if chromatic else 4

    return {
        "primary": int(primary),
        "secondary": int(secondary),
        "accent": int(accent),
        "aspect_ratio": round(aspect, 3),
        "fg_coverage": round(float(fg_mask.mean()), 3),
    }


# ---------------------------------------------------------------------------
# Pluggable Image-to-3D Mesh Backend (Tripo3D / Meshy / fal.ai Hunyuan3D)
# ---------------------------------------------------------------------------

def generate_mesh_from_image_api(image_path: Path, out_glb: Path) -> Path | None:
    """Optional external Image-to-3D API call when TRIPO_API_KEY or FAL_KEY is configured.

    Returns the downloaded .glb path, or None if no 3D API key is configured.
    """
    fal_key = os.environ.get("FAL_KEY")
    if fal_key:
        import base64
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        mime = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
        req = urllib.request.Request(
            "https://fal.run/fal-ai/hunyuan3d/v2",
            data=json.dumps({"input_image_url": f"data:{mime};base64,{b64}"}).encode("utf-8"),
            headers={"Authorization": f"Key {fal_key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        mesh_url = (res.get("model_mesh") or {}).get("url")
        if mesh_url:
            out_glb.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(mesh_url, out_glb)
            return out_glb
    return None


def target_from_ldraw_reference(
    model_path: Path,
    catalog: PartCatalog,
    title: str | None = None,
    domain: str = "vehicle8w",
) -> DesignTarget:
    """Build a DesignTarget directly from an existing LDraw / Studio reference model."""
    loaded = catalog.engine.load_model(model_path, check_overlaps=False)
    if not loaded.get("ok") or not loaded.get("pieces"):
        raise ValueError(f"Could not load reference model: {model_path}")
    tris_all = []
    cols_all = []
    for p in loaded["pieces"]:
        mat = np.asarray(p["matrix"], dtype=np.float64).reshape(4, 4)
        t = catalog.world_triangles(p["part"], mat)
        if not len(t):
            continue
        tris_all.append(t)
        cols_all.append(np.full(len(t), int(p["color"]), dtype=np.int32))
    tris = np.concatenate(tris_all, axis=0)
    cols = np.concatenate(cols_all, axis=0)
    # Normalize ground plane to Y = 0 and center X, Z
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    shift = np.array([-0.5 * (lo[0] + hi[0]), -hi[1], -0.5 * (lo[2] + hi[2])], dtype=np.float64)
    tris = tris + shift
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    # Dominant color palette
    vals, cnts = np.unique(cols, return_counts=True)
    order = np.argsort(-cnts)
    opaque = [int(vals[i]) for i in order if int(vals[i]) not in (36, 40, 41, 46, 47, 57, 0, 71, 72)]
    primary = opaque[0] if opaque else int(vals[order[0]])
    palette = {
        "primary": primary,
        "secondary": 0 if primary != 0 else 72,
        "accent": opaque[1] if len(opaque) > 1 else 4,
        "trim": 0,
        "dark": 72,
        "glass": 40,
        "headlight": 47,
        "taillight": 36,
        "interior": 72,
        "metallic": 179,
        "wheel": 179,
    }
    tgt = DesignTarget(
        title=title or model_path.stem,
        prompt=f"Reference reconstruction of {model_path.stem}",
        domain=domain,
        symmetric_x=True,
        palette=palette,
        bbox_lo=lo,
        bbox_hi=hi,
        triangles=tris,
        tri_normals=compute_triangle_normals(tris),
        tri_colors=cols,
        tri_zones=np.zeros(len(tris), dtype=np.int32),
        zone_names=["body"],
    )
    tgt.build_views(cell=2.0)
    return tgt
