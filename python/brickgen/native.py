"""Python ctypes wrapper around BrickGen's native C++ libbmcore bridge (_brickgen_native.dylib)."""
from __future__ import annotations

import ctypes
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DYLIB = Path(__file__).resolve().parent / "_brickgen_native.dylib"
METADATA_DYLIB = ROOT / ".cache/brickgen/_brickgen_metadata.dylib"
BUILD_SCRIPT = Path(__file__).resolve().parent / "build_native.sh"
KIND_NAMES = ("stud", "clip", "hinge", "technic", "generic")
MAX_CANDS = 8192


class _BgCand(ctypes.Structure):
    _fields_ = [
        ("matrix", ctypes.c_double * 16),
        ("bbox", ctypes.c_double * 6),
        ("grip", ctypes.c_double),
        ("host", ctypes.c_int32),
        ("host_conn", ctypes.c_int32),
        ("conn", ctypes.c_int32),
        ("kind", ctypes.c_int32),
        ("mate_count", ctypes.c_int32),
    ]


class _BgCheck(ctypes.Structure):
    _fields_ = [
        ("pieces", ctypes.c_int32),
        ("overlaps", ctypes.c_int32),
        ("groups", ctypes.c_int32),
        ("largest_group", ctypes.c_int32),
        ("attached", ctypes.c_int32),
        ("stands", ctypes.c_int32),
        ("unsupported", ctypes.c_int32),
        ("tipping", ctypes.c_int32),
        ("margin", ctypes.c_double),
        ("mass", ctypes.c_double),
    ]


class _BgPartInfo(ctypes.Structure):
    _fields_ = [
        ("bbox", ctypes.c_double * 6),
        ("has_mesh", ctypes.c_int32),
        ("num_conns", ctypes.c_int32),
    ]


@dataclass
class CheckResult:
    pieces: int
    overlaps: int
    groups: int
    largest_group: int
    attached: int
    stands: bool
    unsupported: int
    tipping: int
    margin: float
    mass: float

    @property
    def certified(self) -> bool:
        return self.pieces > 0 and self.overlaps == 0 and self.groups == 1 and self.stands


def ensure_built(with_metadata: bool = False) -> Path:
    if not with_metadata:
        if not DYLIB.exists():
            subprocess.run(["bash", str(BUILD_SCRIPT)], check=True)
        return DYLIB
    inputs = (DYLIB.with_suffix(".cpp"), BUILD_SCRIPT, ROOT / "native/build/core/libbmcore.a")
    if not METADATA_DYLIB.exists() or any(p.stat().st_mtime > METADATA_DYLIB.stat().st_mtime for p in inputs):
        subprocess.run(["bash", str(BUILD_SCRIPT), str(METADATA_DYLIB)], check=True)
    return METADATA_DYLIB


class BrickGenNative:
    """High-speed native C++ LEGO geometry, connector, collision & stability engine."""

    def __init__(self, use_studio: bool = True, *, with_metadata: bool = False):
        dylib = ensure_built(with_metadata)
        lib = ctypes.CDLL(str(dylib))

        lib.bg_ctx_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        lib.bg_ctx_create.restype = ctypes.c_void_p
        lib.bg_ctx_destroy.argtypes = [ctypes.c_void_p]
        lib.bg_ctx_destroy.restype = None

        lib.bg_part_info.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(_BgPartInfo)]
        lib.bg_part_info.restype = ctypes.c_int

        lib.bg_world_reset.argtypes = [ctypes.c_void_p]
        lib.bg_world_reset.restype = None
        lib.bg_world_add.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_double)]
        lib.bg_world_add.restype = ctypes.c_int
        lib.bg_world_pop.argtypes = [ctypes.c_void_p]
        lib.bg_world_pop.restype = ctypes.c_int
        lib.bg_world_size.argtypes = [ctypes.c_void_p]
        lib.bg_world_size.restype = ctypes.c_int
        lib.bg_world_hits.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_double)]
        lib.bg_world_hits.restype = ctypes.c_int

        lib.bg_world_candidates.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int32),
            ctypes.c_int,
            ctypes.POINTER(_BgCand),
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        lib.bg_world_candidates.restype = ctypes.c_int

        lib.bg_world_check.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BgCheck)]
        lib.bg_world_check.restype = ctypes.c_int
        self._last_insertion = getattr(lib, "bg_world_last_insertion_json", None)
        if self._last_insertion is not None:
            self._last_insertion.argtypes = [ctypes.c_void_p]
            self._last_insertion.restype = ctypes.c_char_p

        lib.bg_load_model_json.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.bg_load_model_json.restype = ctypes.c_char_p
        detailed = getattr(lib, "bg_load_model_detailed_json", None)
        if detailed is not None:
            detailed.argtypes = lib.bg_load_model_json.argtypes
            detailed.restype = ctypes.c_char_p

        lib.bg_car_sdf_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.bg_car_sdf_set.restype = ctypes.c_char_p
        lib.bg_car_sdf_render_sheet.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.bg_car_sdf_render_sheet.restype = ctypes.c_int
        lib.bg_car_sdf_eval_batch.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_double),
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_int32),
        ]
        lib.bg_car_sdf_eval_batch.restype = ctypes.c_int
        lib.bg_car_sdf_sample_surface.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.c_int,
        ]
        lib.bg_car_sdf_sample_surface.restype = ctypes.c_int
        lib.bg_world_diagnose_sdf_json.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_double,
            ctypes.c_int,
        ]
        lib.bg_world_diagnose_sdf_json.restype = ctypes.c_char_p
        lib.bg_world_free_connectors_json.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int32),
            ctypes.c_int,
        ]
        lib.bg_world_free_connectors_json.restype = ctypes.c_char_p

        self._lib = lib
        ldraw = str(ROOT / "public/ldraw").encode()
        shadow = str(ROOT / "vendor/LDCadShadowLibrary").encode()
        data = str(ROOT / "native/data").encode()
        self._ctx = lib.bg_ctx_create(ldraw, shadow, data, 1 if use_studio else 0)
        if not self._ctx:
            raise RuntimeError("bg_ctx_create failed")
        self._buf = (_BgCand * MAX_CANDS)()
        self._part_cache: dict[str, tuple[np.ndarray, bool, int]] = {}

    def close(self) -> None:
        if getattr(self, "_ctx", None):
            self._lib.bg_ctx_destroy(self._ctx)
            self._ctx = None

    def __del__(self):
        self.close()

    def part_info(self, part: str) -> tuple[np.ndarray, bool, int]:
        """Returns (local_bbox[6], has_mesh, num_conns) in LDraw LDU."""
        res = self._part_cache.get(part)
        if res is not None:
            return res
        info = _BgPartInfo()
        self._lib.bg_part_info(self._ctx, part.encode(), ctypes.byref(info))
        out = (np.array(info.bbox, dtype=np.float32), bool(info.has_mesh), int(info.num_conns))
        self._part_cache[part] = out
        return out

    def load_model(self, path: str | Path, check_overlaps: bool = False, check_stability: bool = False,
                   *, detailed: bool = False) -> dict:
        loader = self._lib.bg_load_model_json
        if detailed:
            loader = getattr(self._lib, "bg_load_model_detailed_json", None)
            if loader is None:
                raise RuntimeError("Rebuild BrickGen's native library with python/brickgen/build_native.sh")
        raw = loader(
            self._ctx, str(path).encode(), 1 if check_overlaps else 0, 1 if check_stability else 0
        )
        if not raw:
            return {"ok": False, "error": "null response"}
        return json.loads(raw.decode("utf-8"))

    # ---- Incremental GenWorld API ----

    def reset(self) -> None:
        self._lib.bg_world_reset(self._ctx)

    def add(self, part: str, color: int, matrix: np.ndarray) -> int:
        m = np.ascontiguousarray(np.asarray(matrix, dtype=np.float64).reshape(16))
        return int(self._lib.bg_world_add(self._ctx, part.encode(), int(color), m.ctypes.data_as(ctypes.POINTER(ctypes.c_double))))

    def pop(self) -> bool:
        return bool(self._lib.bg_world_pop(self._ctx))

    def size(self) -> int:
        return int(self._lib.bg_world_size(self._ctx))

    def hits(self, part: str, matrix: np.ndarray) -> bool:
        m = np.ascontiguousarray(np.asarray(matrix, dtype=np.float64).reshape(16))
        return bool(self._lib.bg_world_hits(self._ctx, part.encode(), m.ctypes.data_as(ctypes.POINTER(ctypes.c_double))))

    def candidates(
        self,
        part: str,
        hosts: list[int] | np.ndarray | None = None,
        max_out: int = 2048,
        fine_angles: bool = False,
        filter_collisions: bool = True,
    ) -> dict[str, np.ndarray]:
        """Enumerate exact mated (and optionally collision-free) poses for `part`.

        Returns vectorized numpy arrays for fast scoring:
          matrices: (M, 4, 4) float64
          bboxes:   (M, 6) float32  [min_x, min_y, min_z, max_x, max_y, max_z] in LDraw LDU
          hosts:    (M,) int32
          kinds:    (M,) int32
          grips:    (M,) float32
          mates:    (M,) int32
        """
        cap = min(max_out, MAX_CANDS)
        if hosts is not None and len(hosts) > 0:
            h_arr = np.ascontiguousarray(np.asarray(hosts, dtype=np.int32))
            h_ptr = h_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_int32))
            n_h = len(h_arr)
        else:
            h_ptr = ctypes.POINTER(ctypes.c_int32)()
            n_h = 0

        n = int(
            self._lib.bg_world_candidates(
                self._ctx,
                part.encode(),
                h_ptr,
                n_h,
                self._buf,
                cap,
                1 if fine_angles else 0,
                1 if filter_collisions else 0,
            )
        )
        if n == 0:
            return {
                "matrices": np.zeros((0, 4, 4), dtype=np.float64),
                "bboxes": np.zeros((0, 6), dtype=np.float32),
                "hosts": np.zeros((0,), dtype=np.int32),
                "kinds": np.zeros((0,), dtype=np.int32),
                "grips": np.zeros((0,), dtype=np.float32),
                "mates": np.zeros((0,), dtype=np.int32),
            }
        # Bulk view directly into ctypes struct array
        mats = np.empty((n, 4, 4), dtype=np.float64)
        bboxes = np.empty((n, 6), dtype=np.float32)
        h_out = np.empty(n, dtype=np.int32)
        k_out = np.empty(n, dtype=np.int32)
        g_out = np.empty(n, dtype=np.float32)
        m_out = np.empty(n, dtype=np.int32)
        buf = self._buf
        for i in range(n):
            c = buf[i]
            mats[i] = np.frombuffer(c.matrix, dtype=np.float64).reshape(4, 4)
            bboxes[i] = np.frombuffer(c.bbox, dtype=np.float64)
            h_out[i] = c.host
            k_out[i] = c.kind
            g_out[i] = c.grip
            m_out[i] = c.mate_count
        return {
            "matrices": mats,
            "bboxes": bboxes,
            "hosts": h_out,
            "kinds": k_out,
            "grips": g_out,
            "mates": m_out,
        }

    def check(self) -> CheckResult:
        chk = _BgCheck()
        self._lib.bg_world_check(self._ctx, ctypes.byref(chk))
        return CheckResult(
            pieces=int(chk.pieces),
            overlaps=int(chk.overlaps),
            groups=int(chk.groups),
            largest_group=int(chk.largest_group),
            attached=int(chk.attached),
            stands=bool(chk.stands),
            unsupported=int(chk.unsupported),
            tipping=int(chk.tipping),
            margin=float(chk.margin),
            mass=float(chk.mass),
        )

    def last_insertion(self) -> dict:
        """Check insertion of the last brick after validating the world's rest state."""
        if self.size() < 2:
            raise ValueError("Insertion requires a placed context and a candidate brick")
        if self._last_insertion is None:
            raise RuntimeError("Rebuild the native bridge or open it with with_metadata=True")
        raw = self._last_insertion(self._ctx)
        if not raw:
            raise RuntimeError("Native insertion planning failed")
        return json.loads(raw)

    # ---- Forge v3 Analytic CarSdf, Isosurface Sampler, Diagnostics & Free Connectors ----

    def set_car_sdf(self, params: dict | str = "speed_champ_8w_supercar") -> dict:
        """Configure the active C++20 parametric CarSdf from a preset name, custom dict, or DNA dict."""
        payload = {"preset": params} if isinstance(params, str) else dict(params)
        raw = self._lib.bg_car_sdf_set(self._ctx, json.dumps(payload).encode("utf-8"))
        if not raw:
            return {"ok": False, "error": "null response"}
        return json.loads(raw.decode("utf-8"))

    def render_car_sdf_sheet(self, out_png: str | Path, title: str = "") -> Path:
        """Render the 8-panel Stage-0 CarSdf ruler-grid / normal-map / zone-ID blueprint sheet."""
        p = Path(out_png)
        p.parent.mkdir(parents=True, exist_ok=True)
        ok = self._lib.bg_car_sdf_render_sheet(self._ctx, str(p).encode("utf-8"), title.encode("utf-8"))
        if not ok:
            raise RuntimeError(f"bg_car_sdf_render_sheet failed for {p}")
        return p

    def eval_car_sdf_batch(self, pts_ldraw: np.ndarray, with_normals: bool = True) -> dict[str, np.ndarray]:
        """Evaluate analytic CarSdf f(p), outward normal n(p), and semantic zone(p) on an (N, 3) LDraw point array."""
        pts = np.ascontiguousarray(np.asarray(pts_ldraw, dtype=np.float64).reshape(-1, 3))
        n = len(pts)
        dists = np.empty(n, dtype=np.float64)
        zones = np.empty(n, dtype=np.int32)
        norms = np.empty((n, 3), dtype=np.float64) if with_normals else None
        self._lib.bg_car_sdf_eval_batch(
            self._ctx,
            pts.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
            n,
            dists.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
            norms.ctypes.data_as(ctypes.POINTER(ctypes.c_double)) if norms is not None else ctypes.POINTER(ctypes.c_double)(),
            zones.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        )
        out: dict[str, np.ndarray] = {"dist": dists, "zone": zones}
        if norms is not None:
            out["normal"] = norms
        return out

    def sample_car_sdf_surface(
        self,
        grid_step_ldu: float = 4.0,
        half_x_only: bool = True,
        max_out: int = 32768,
    ) -> dict[str, np.ndarray]:
        """Sample Newton-projected oriented surfels {pos, normal, curvature, zone} on the CarSdf zero isosurface."""
        pos = np.empty((max_out, 3), dtype=np.float64)
        norm = np.empty((max_out, 3), dtype=np.float64)
        curv = np.empty(max_out, dtype=np.float64)
        zone = np.empty(max_out, dtype=np.int32)
        n = int(
            self._lib.bg_car_sdf_sample_surface(
                self._ctx,
                float(grid_step_ldu),
                1 if half_x_only else 0,
                pos.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                norm.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                curv.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                zone.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
                int(max_out),
            )
        )
        return {
            "pos": pos[:n],
            "normal": norm[:n],
            "curvature": curv[:n],
            "zone": zone[:n],
        }

    def diagnose_sdf(
        self,
        out_png: str | Path | None = None,
        title: str = "",
        max_err_gate: float = 5.0,
        flip_z: bool = False,
    ) -> dict:
        """Evaluate live GenWorld against active CarSdf (mean/p95 error, IoU, seam gaps, entropy, slab%) + optional PNG."""
        out_s = str(out_png) if out_png is not None else ""
        if out_png is not None:
            Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        raw = self._lib.bg_world_diagnose_sdf_json(
            self._ctx,
            out_s.encode("utf-8"),
            title.encode("utf-8"),
            float(max_err_gate),
            1 if flip_z else 0,
        )
        if not raw:
            return {"ok": False, "error": "null response"}
        return json.loads(raw.decode("utf-8"))

    def free_connectors(self, piece_ids: list[int] | None = None) -> dict:
        """Query free stud connectors and connected component group IDs for SNOT skeleton routing."""
        if piece_ids:
            arr = np.ascontiguousarray(np.asarray(piece_ids, dtype=np.int32))
            ptr = arr.ctypes.data_as(ctypes.POINTER(ctypes.c_int32))
            n = len(arr)
        else:
            ptr = ctypes.POINTER(ctypes.c_int32)()
            n = 0
        raw = self._lib.bg_world_free_connectors_json(self._ctx, ptr, n)
        if not raw:
            return {"ok": False, "connectors": []}
        return json.loads(raw.decode("utf-8"))
