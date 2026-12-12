#!/usr/bin/env python3
"""BrickMotion Forge Phase 3A — 350-Part AFOL Shape Dictionary.

Combines:
  1. Corpus usage statistics across all 284+ real Studio `.io` MOCs
  2. Live C++20 `bm forge serve` exact `part_info` (bbox, connectors, legal colours, mirror twin)
  3. LDraw `.dat` header + triangle surface analysis (slope angle, low-end axis, studless score,
     shape category, and half-stud x half-plate occupancy bounds)

Writes a fast-loading `native/data/forge/part_dict.json` used by the Surface-First SNOT
and Curved-Slope Brickification Solver (`surface_solver.py`) and Multi-Agent Orchestrator.
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import DEFAULT_LDRAW_DIR, ForgeClient  # noqa: E402
from forge.motif_miner import DEFAULT_CORPUS_DIR, _flatten_submodel, _parse_mpd, _read_io_text  # noqa: E402

DEFAULT_DICT_PATH = REPO_ROOT / "native" / "data" / "forge" / "part_dict.json"

# Essential AFOL surface, SNOT, curved-slope, wedge, and structural parts guaranteed in dictionary
CORE_AFOL_PARTS: List[str] = [
    # Curved slopes (the backbone of smooth AFOL vehicle bodywork)
    "11477", "15068", "50950", "85984", "54200", "24201", "93273", "29119", "29120",
    "61678", "6091", "32803", "80177", "80178", "41769", "41770", "71771", "71772",
    "24309", "79756", "3573", "49307", "30602", "5091", "5092", "65634", "65635",
    # Straight slopes & inverted slopes
    "3040b", "3039", "3037", "3038", "3298", "4286", "85984", "54200", "92946",
    "3665", "3660", "3747b", "2449", "4865b", "2877", "61409", "4515", "4287",
    # Wedge plates & slopes (tapered noses, wings, cowls)
    "43722", "43723", "41769", "41770", "41747", "41748", "24299", "24307",
    "54383", "54384", "43710", "43711", "43720", "43721", "50946", "65429", "65426",
    "30357", "27507", "35787", "22385", "48933", "26601", "2450",
    # Smooth tiles & jumpers
    "3070b", "3069b", "63864", "2431", "6636", "4162", "3068b", "26603", "87079",
    "14719", "25269", "98138", "2412b", "15573", "3794b", "87580", "34103", "11203",
    "35787", "22385", "69729", "68869",
    # SNOT brackets & studs-on-side bricks
    "99780", "99781", "44728", "99207", "99206", "36840", "36841", "73825", "79389",
    "4070", "87087", "4733", "47905", "22885", "11211", "32952", "2436b", "42446",
    "26604", "4081b", "36840", "79389",
    # Plates & bricks (structural running-bond core)
    "3024", "3023", "3623", "3710", "3666", "3460", "4477", "78329",
    "3022", "3021", "3020", "3795", "3034", "3832", "2445",
    "3031", "3032", "3035", "3036", "3030", "3033", "3029", "3028",
    "3005", "3004", "3622", "3010", "3009", "3008", "3003", "3002", "3001",
    # Arches, hinges, wheels, steering, glass
    "65633", "65734", "35789", "50745", "18974", "98282", "6005", "3307", "6182",
    "3937", "3938", "2429", "2430", "3830", "3831", "44301", "44302", "48336", "60470b",
    "56145", "44309", "37195", "3700", "3705", "2819", "3829c01", "4079b", "3062b",
    "4589b", "6141", "4073", "85861", "48729b", "2540", "30374", "3957b", "4599b",
]


def _read_dat_title(ldraw_dir: Path, part_id: str) -> str:
    p = ldraw_dir / "parts" / f"{part_id}.dat"
    if not p.exists():
        return ""
    try:
        with p.open("r", encoding="utf-8", errors="ignore") as f:
            first = f.readline().strip()
        if first.startswith("0 "):
            return first[2:].strip()
        return first
    except OSError:
        return ""


def _parse_dat_top_triangles(ldraw_dir: Path, part_id: str, max_tris: int = 800) -> List[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Collects top-level & 1-level subfile triangle/quad polygons from an LDraw .dat file
    for computing accurate slope normal & low-end direction."""
    p = ldraw_dir / "parts" / f"{part_id}.dat"
    if not p.exists():
        return []
    tris: List[Tuple[np.ndarray, np.ndarray, np.ndarray]] = []

    def _visit(path: Path, mat: np.ndarray, off: np.ndarray, depth: int) -> None:
        if depth > 2 or len(tris) >= max_tris or not path.exists():
            return
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        for raw in lines:
            if len(tris) >= max_tris:
                return
            s = raw.strip()
            if not s:
                continue
            code = s[0]
            if code == "3":
                toks = s.split()
                if len(toks) >= 11:
                    try:
                        v = [float(x) for x in toks[2:11]]
                        p0 = off + mat @ np.array(v[0:3])
                        p1 = off + mat @ np.array(v[3:6])
                        p2 = off + mat @ np.array(v[6:9])
                        tris.append((p0, p1, p2))
                    except ValueError:
                        pass
            elif code == "4":
                toks = s.split()
                if len(toks) >= 14:
                    try:
                        v = [float(x) for x in toks[2:14]]
                        p0 = off + mat @ np.array(v[0:3])
                        p1 = off + mat @ np.array(v[3:6])
                        p2 = off + mat @ np.array(v[6:9])
                        p3 = off + mat @ np.array(v[9:12])
                        tris.append((p0, p1, p2))
                        tris.append((p0, p2, p3))
                    except ValueError:
                        pass
            elif code == "1" and depth < 2:
                toks = s.split(None, 14)
                if len(toks) >= 15:
                    ref = toks[14].strip().replace("\\", "/").lower()
                    if "stud" in ref or "logo" in ref:
                        continue
                    try:
                        vals = [float(x) for x in toks[2:14]]
                    except ValueError:
                        continue
                    sub_off = off + mat @ np.array(vals[0:3])
                    sub_mat = mat @ np.array(vals[3:12]).reshape((3, 3))
                    cand = ldraw_dir / "parts" / ref
                    if not cand.exists():
                        cand = ldraw_dir / "p" / ref
                    if cand.exists():
                        _visit(cand, sub_mat, sub_off, depth + 1)

    _visit(p, np.eye(3), np.zeros(3), 0)
    return tris


def _classify_part(title: str, part_id: str, conns: Sequence[Dict[str, Any]], bbox_size: Sequence[float]) -> str:
    tl = title.lower()
    if "bracket" in tl:
        return "snot_bracket"
    if "studs on" in tl or "stud on" in tl or "headlight" in tl or part_id in ("4070", "87087", "4733", "47905", "22885", "11211", "32952"):
        return "snot_brick"
    if "slope" in tl and "curved" in tl:
        return "curved_slope"
    if "slope" in tl and "inverted" in tl:
        return "inverted_slope"
    if "slope" in tl:
        return "straight_slope"
    if "wedge" in tl:
        return "wedge_plate" if bbox_size[1] <= 12.0 else "wedge_slope"
    if "mudguard" in tl or "arch" in tl:
        return "arch"
    if "hinge" in tl:
        return "hinge"
    if "tile" in tl:
        if "grille" in tl:
            return "grille_tile"
        return "tile"
    if "jumper" in tl or "1 stud" in tl and "plate" in tl:
        return "jumper"
    if "tyre" in tl or "tire" in tl or "wheel" in tl:
        return "wheel"
    if "windscreen" in tl or "windshield" in tl:
        return "windscreen"
    if "technic" in tl:
        return "technic"
    if "plate" in tl:
        return "plate"
    if "brick" in tl:
        return "brick"
    return "detail"


def _analyze_slope_geometry(
    tris: Sequence[Tuple[np.ndarray, np.ndarray, np.ndarray]],
    category: str,
    bmin: np.ndarray,
    bmax: np.ndarray,
) -> Tuple[List[float], float, List[float]]:
    """Computes (mean_surface_normal, slope_deg, low_dir_xz) in LDraw local space (-Y is up).
    For flat tops (tiles/plates/bricks), normal is [0, -1, 0], slope_deg = 0.
    For curved/straight slopes, computes the area-weighted mean normal of oblique upward faces!
    """
    if category in ("tile", "grille_tile", "plate", "brick", "jumper"):
        return [0.0, -1.0, 0.0], 0.0, [0.0, 0.0, 0.0]

    oblique_sum = np.zeros(3, dtype=np.float64)
    oblique_area = 0.0
    for p0, p1, p2 in tris:
        cross = np.cross(p1 - p0, p2 - p0)
        area = 0.5 * float(np.linalg.norm(cross))
        if area < 1.0:
            continue
        n = cross / (2.0 * area)
        # LDraw winding varies; orient upward-ish faces toward -Y (or +Y for inverted slopes)
        if category == "inverted_slope":
            if n[1] < 0:
                n = -n
            if 0.15 < n[1] < 0.98:
                oblique_sum += n * area
                oblique_area += area
        else:
            if n[1] > 0:
                n = -n
            if -0.98 < n[1] < -0.12:
                # Confirm triangle lies near upper surface (not bottom cavity)
                cy = (p0[1] + p1[1] + p2[1]) / 3.0
                if cy < bmax[1] - 2.0:
                    oblique_sum += n * area
                    oblique_area += area

    if oblique_area > 5.0 and np.linalg.norm(oblique_sum) > 1e-6:
        mn = oblique_sum / np.linalg.norm(oblique_sum)
        # Ensure normal points in horizontal direction of the LOWER lip
        # Compare mean Y on +X/-X and +Z/-Z halves of triangles!
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, abs(float(mn[1]))))))
        # Estimate low-end axis from top-most vertices near each boundary
        low_xz = np.array([mn[0], 0.0, mn[2]], dtype=np.float64)
        ln = float(np.linalg.norm(low_xz))
        if ln > 1e-4:
            low_xz /= ln
        return [round(float(mn[0]), 4), round(float(mn[1]), 4), round(float(mn[2]), 4)], round(tilt, 1), [round(float(low_xz[0]), 3), 0.0, round(float(low_xz[2]), 3)]

    return [0.0, -1.0, 0.0], 0.0, [0.0, 0.0, 0.0]


def _mine_corpus_part_frequencies(corpus_dir: Path) -> collections.Counter[str]:
    counts: collections.Counter[str] = collections.Counter()
    if not corpus_dir.exists():
        return counts
    for fpath in sorted(corpus_dir.iterdir()):
        if not fpath.is_file() or fpath.suffix.lower() not in (".io", ".mpd", ".ldr"):
            continue
        text = _read_io_text(fpath)
        if not text:
            continue
        root_key, sections = _parse_mpd(text)
        for lp in _flatten_submodel(root_key, sections):
            counts[lp.part] += 1
    return counts


def build_part_dictionary(
    corpus_dir: Path = DEFAULT_CORPUS_DIR,
    ldraw_dir: Path = DEFAULT_LDRAW_DIR,
    out_path: Path = DEFAULT_DICT_PATH,
    top_n: int = 350,
    verbose: bool = True,
) -> Dict[str, Any]:
    """Builds the 350-part AFOL Shape Dictionary using corpus stats + live C++ `bm forge serve`."""
    freq = _mine_corpus_part_frequencies(corpus_dir)
    # Union of guaranteed core AFOL parts + top_n most frequent real MOC parts
    ordered_parts: List[str] = []
    seen: set[str] = set()
    for p in CORE_AFOL_PARTS:
        pl = p.lower().removesuffix(".dat")
        if pl not in seen:
            ordered_parts.append(pl)
            seen.add(pl)
    for p, _ in freq.most_common(top_n + 120):
        pl = p.lower().removesuffix(".dat")
        if pl not in seen and len(ordered_parts) < top_n + 40:
            ordered_parts.append(pl)
            seen.add(pl)

    entries: Dict[str, Dict[str, Any]] = {}
    cat_counts: collections.Counter[str] = collections.Counter()

    with ForgeClient(ldraw_dir=ldraw_dir) as client:
        for pid in ordered_parts:
            if len(entries) >= top_n:
                break
            try:
                info = client.part_info(pid)
            except Exception:
                continue
            bb = info.get("bbox")
            if not bb or len(bb) < 6:
                continue
            bmin = np.array([bb[0], bb[2], bb[4]], dtype=np.float64)
            bmax = np.array([bb[1], bb[3], bb[5]], dtype=np.float64)
            bsize = bmax - bmin
            if float(np.max(bsize)) <= 0.1:
                continue

            title = _read_dat_title(ldraw_dir, pid)
            conns = info.get("connectors", [])
            category = _classify_part(title, pid, conns, bsize)

            # Count top male studs (axis near [0, -1, 0]) and side SNOT connectors (|ny| < 0.35)
            top_studs = 0
            bottom_antis = 0
            snot_conns = 0
            snot_dirs: List[List[float]] = []
            for c in conns:
                n = c.get("axis", [0, 0, 0])
                is_male = str(c.get("gender", "")).upper() == "M"
                if is_male and n[1] < -0.8:
                    top_studs += 1
                elif (not is_male) and abs(n[1]) > 0.8:
                    bottom_antis += 1
                elif abs(n[1]) < 0.35:
                    snot_conns += 1
                    nd = [round(float(n[0]), 2), round(float(n[1]), 2), round(float(n[2]), 2)]
                    if nd not in snot_dirs:
                        snot_dirs.append(nd)

            # Studless smoothness score: 1.0 if zero exposed top studs, else penalized
            if category in ("tile", "grille_tile"):
                smoothness = 1.0
            elif category in ("curved_slope", "straight_slope", "wedge_slope") and top_studs == 0:
                smoothness = 0.96
            elif top_studs == 0:
                smoothness = 0.90
            else:
                area_studs = max(1.0, (bsize[0] / 20.0) * (bsize[2] / 20.0))
                smoothness = max(0.0, round(1.0 - min(1.0, top_studs / area_studs), 2))

            tris = _parse_dat_top_triangles(ldraw_dir, pid)
            surf_n, slope_deg, low_dir = _analyze_slope_geometry(tris, category, bmin, bmax)

            # Quantized size in studs (X, Z) and plates (Y)
            studs_x = max(1, int(round(float(bsize[0]) / 20.0)))
            studs_z = max(1, int(round(float(bsize[2]) / 20.0)))
            # Subtract ~4 LDU stud height if part has top studs
            body_h = float(bsize[1]) - (4.0 if top_studs > 0 and float(bsize[1]) > 9.0 else 0.0)
            plates_y = max(1, int(round(body_h / 8.0)))

            entries[pid] = {
                "part": pid,
                "title": title[:80],
                "category": category,
                "corpus_freq": int(freq.get(pid, 0)),
                "bbox_min": [round(float(v), 2) for v in bmin],
                "bbox_max": [round(float(v), 2) for v in bmax],
                "studs_x": studs_x,
                "plates_y": plates_y,
                "studs_z": studs_z,
                "top_studs": top_studs,
                "bottom_antis": bottom_antis,
                "snot_conns": snot_conns,
                "snot_dirs": snot_dirs,
                "smoothness": smoothness,
                "surface_normal": surf_n,
                "slope_deg": slope_deg,
                "low_dir": low_dir,
                "colours_count": len(info.get("legal_colours", [])),
                "colours": info.get("legal_colours", []),
                "mirror_part": info.get("mirror_twin", pid),
                "mirror_plane": info.get("mirror_plane", "x"),
            }
            cat_counts[category] += 1

    payload = {
        "version": 1,
        "count": len(entries),
        "categories": dict(cat_counts.most_common()),
        "parts": entries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    if verbose:
        print(
            f"[part_dict] Built {len(entries)}-part AFOL Shape Dictionary -> {out_path} "
            f"({out_path.stat().st_size / 1024:.1f} KB)"
        )
        print(f"  Categories: {dict(cat_counts.most_common())}")
    return payload


class PartDictionary:
    """Fast lookup and normal/shape matcher over the 350-part AFOL Shape Dictionary."""

    def __init__(self, data: Dict[str, Any]) -> None:
        self.meta = {k: v for k, v in data.items() if k != "parts"}
        self.parts: Dict[str, Dict[str, Any]] = dict(data.get("parts", {}))
        self._colour_sets: Dict[str, set[int]] = {
            pid: set(info.get("colours", [])) for pid, info in self.parts.items()
        }

    @classmethod
    def load(cls, path: Path = DEFAULT_DICT_PATH) -> "PartDictionary":
        if not path.exists():
            raise FileNotFoundError(
                f"PartDictionary not found at {path}. Run `python python/forge/part_dict.py` first."
            )
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @classmethod
    def load_default(cls) -> "PartDictionary":
        return cls.load(DEFAULT_DICT_PATH)

    def get(self, part_id: str) -> Optional[Dict[str, Any]]:
        return self.parts.get(part_id.lower().removesuffix(".dat"))

    def supports_colour(self, part_id: str, color: int) -> bool:
        s = self._colour_sets.get(part_id.lower().removesuffix(".dat"))
        if not s:
            return True
        return int(color) in s

    def by_category(self, *categories: str, color: Optional[int] = None) -> List[Dict[str, Any]]:
        cset = set(categories)
        out = [
            info for pid, info in self.parts.items()
            if info["category"] in cset and (color is None or self.supports_colour(pid, color))
        ]
        out.sort(key=lambda x: (x["smoothness"], x["corpus_freq"]), reverse=True)
        return out

    def best_surface_candidates(
        self,
        target_slope_deg: float,
        *,
        max_width_studs: int = 4,
        max_length_studs: int = 4,
        color: Optional[int] = None,
        prefer_curved: bool = True,
    ) -> List[Dict[str, Any]]:
        """Rank parts whose surface slope matches `target_slope_deg` (0° = flat tile, 15..50° = curved/straight slope)."""
        cats = ("tile",) if target_slope_deg < 8.0 else (
            ("curved_slope", "straight_slope", "wedge_slope") if prefer_curved else ("straight_slope", "curved_slope")
        )
        cands = self.by_category(*cats, color=color)
        scored: List[Tuple[float, Dict[str, Any]]] = []
        for info in cands:
            if info["studs_x"] > max_width_studs or info["studs_z"] > max_length_studs:
                continue
            err = abs(info["slope_deg"] - target_slope_deg)
            bonus = 4.0 if (prefer_curved and info["category"] == "curved_slope") else 0.0
            score = -err + bonus + info["smoothness"] * 5.0
            scored.append((score, info))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [x[1] for x in scored]


def main() -> None:
    ap = argparse.ArgumentParser(description="Build 350-part AFOL Shape Dictionary.")
    ap.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR)
    ap.add_argument("--ldraw", type=Path, default=DEFAULT_LDRAW_DIR)
    ap.add_argument("--out", type=Path, default=DEFAULT_DICT_PATH)
    ap.add_argument("--top-n", type=int, default=350)
    args = ap.parse_args()
    build_part_dictionary(args.corpus, args.ldraw, args.out, top_n=args.top_n)


if __name__ == "__main__":
    main()
