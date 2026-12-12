"""Automated Human Subassembly Motif Atlas Miner & Anchor-Exact Retriever.

Mines genuine connected, colour-abstracted, 2..10-piece exterior+SNOT-carrier
subassemblies directly from human LEGO MOCs (e.g. `../BrickMotion-Data/MOC/cars8`
or any user-supplied `.ldr`/`.mpd`/`.io` human MOC) using `libbmcore`'s exact
native mate graph.

Crucial geometric property:
  Every motif is normalized into its ANCHOR CARRIER'S EXACT LOCAL FRAME:
      M_local[k] = inv(M_anchor) @ M_world[k]
  so `M_local[0] == I` (the SNOT carrier / bracket / headlight brick itself).
  When grafted onto ANY target build at ANY orientation (front/rear/left/right)
  by snapping/placing the anchor carrier at `M_world_anchor`, every sculpted
  exterior piece transforms rigidly as `M_world_anchor @ M_local[k]`, preserving
  100% exact native `libbmcore` stud/anti-stud mates regardless of the source
  MOC's original coordinate heading!
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from hashlib import sha1
import json
from pathlib import Path
import re
from typing import Any

import numpy as np

from brickgen.native import BrickGenNative, ROOT
from brickgen.part_knowledge import DEFAULT_DATA, part_id

DEFAULT_ATLAS_PATH = ROOT / ".cache/brickgen/human-motif-atlas.json"

SNOT_CARRIERS = {
    "99780", "99781", "99207", "99206", "36840", "36841", "4070", "87087",
    "4733", "3386", "44728", "73825", "79389", "22885", "47905", "11211", "32952",
}
# Carriers whose local -Z face is their primary outward SNOT stud plane and local +Y is bottom
STANDARD_BRACKET_CARRIERS = {
    "99780", "99781", "99207", "99206", "36840", "36841", "44728", "73825", "79389", "4070", "87087",
}
SCULPT_EXTERIOR = {
    "11477", "15068", "50950", "93273", "61678", "49307", "24201",
    "29119", "29120", "80177", "80178", "5091", "5092", "35787", "25269", "24246", "22385",
    "54200", "85984", "3040b", "3069b", "3070b", "2431", "63864", "6636", "3068b",
    "87079", "2412b", "61409", "98138", "6141", "4073", "3062b", "15712", "60478", "33909",
    "24299", "24307", "43722", "43723",
}
CURVED_SLOPE_PARTS = {"11477", "15068", "50950", "93273", "61678", "24201", "29119", "29120", "80177", "80178"}
CHEESE_PARTS = {"54200", "85984"}
WEDGE_TILE_PARTS = {"35787", "5091", "5092", "22385", "25269", "24299", "24307"}
LIGHT_COLORS = {36, 46, 47, 57, 41, 42}
HEADLIGHT_COLORS = {47, 46, 57, 41}
TAILLIGHT_COLORS = {36, 57}
GRILLE_PARTS = {"2412b", "2412a", "2412", "61409", "3070b", "3069b", "54200"}
EXHAUST_PARTS = {"3062b", "6141", "4589b", "4589", "4073", "75937", "62462"}
CLIP_WING_PARTS = {"15712", "60478", "61252", "48336", "2540", "4085"}
NEUTRAL_TRIM = {0, 71, 72, 7, 8, 148, 179}
WINDSCREEN_PARTS = {"65632", "65633", "4176", "62360", "35315", "92583", "84954", "50986"}


def _abstract_color(color: int, primary_color: int) -> str:
    if color in TAILLIGHT_COLORS:
        return "taillight"
    if color in HEADLIGHT_COLORS:
        return "headlight"
    if color == 40:
        return "glass"
    if color in (179, 297, 148, 383):
        return "metallic"
    if color == primary_color:
        return "primary"
    if color in (0, 72):
        return "trim"
    if color in (71, 15):
        return "secondary"
    return "accent"


@dataclass
class MotifPiece:
    part: str
    color_role: str
    matrix: list[float]  # 16 floats row-major 4x4 in ANCHOR-RELATIVE local frame (piece[0] == I)


@dataclass
class HumanMotif:
    motif_id: str
    role: str              # grille, headlight, taillight, side_flank, fender_curve, spoiler, exhaust
    face: str              # front, rear, left, right, up
    dims: list[float]      # [dx, dy, dz] in LDU (in anchor-local space!)
    pieces: list[MotifPiece]
    snot_count: int
    smooth_ratio: float
    signature: list[float] # 64-element normalized 8x8 exterior shape profile
    anchor_part: str = ""
    idioms: list[str] = field(default_factory=list)
    anchor_relative: bool = True
    sources: list[str] = field(default_factory=list)
    frequency: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "motif_id": self.motif_id,
            "role": self.role,
            "face": self.face,
            "dims": [round(x, 2) for x in self.dims],
            "anchor_part": self.anchor_part or (self.pieces[0].part if self.pieces else ""),
            "idioms": self.idioms,
            "anchor_relative": self.anchor_relative,
            "pieces": [{"part": p.part, "color_role": p.color_role, "matrix": [round(v, 4) for v in p.matrix]} for p in self.pieces],
            "snot_count": self.snot_count,
            "smooth_ratio": round(self.smooth_ratio, 3),
            "signature": [round(x, 3) for x in self.signature],
            "sources": self.sources[:8],
            "frequency": self.frequency,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> HumanMotif:
        pieces = [MotifPiece(p["part"], p["color_role"], list(p["matrix"])) for p in d["pieces"]]
        return cls(
            motif_id=d["motif_id"],
            role=d["role"],
            face=d["face"],
            dims=list(d["dims"]),
            pieces=pieces,
            snot_count=int(d["snot_count"]),
            smooth_ratio=float(d["smooth_ratio"]),
            signature=list(d["signature"]),
            anchor_part=str(d.get("anchor_part") or (pieces[0].part if pieces else "")),
            idioms=list(d.get("idioms", [])),
            anchor_relative=bool(d.get("anchor_relative", False)),
            sources=list(d.get("sources", [])),
            frequency=int(d.get("frequency", 1)),
        )


def _compute_8x8_signature(centers: np.ndarray, face: str) -> list[float]:
    """Compute a compact 8x8 normalized density signature in the motif's outward view plane."""
    if not len(centers):
        return [0.0] * 64
    # In anchor-local space, anchor outward face is -Z -> view plane is (X, Y)
    u, v = centers[:, 0], centers[:, 1]
    u0, u1 = float(u.min()), float(u.max())
    v0, v1 = float(v.min()), float(v.max())
    du = max(u1 - u0, 10.0)
    dv = max(v1 - v0, 10.0)
    grid = np.zeros((8, 8), dtype=np.float64)
    for ui, vi in zip(u, v):
        ix = min(7, max(0, int((ui - u0) / du * 7.99)))
        iy = min(7, max(0, int((vi - v0) / dv * 7.99)))
        grid[iy, ix] += 1.0
    m = grid.max()
    if m > 0:
        grid /= m
    return grid.ravel().tolist()


def detect_model_canonical_axes(names: list[str], colors: list[int], mats: np.ndarray) -> tuple[int, float]:
    """Detect longitudinal axis (0 for X, 2 for Z) and forward sign (-1 or +1) of a human vehicle MOC.

    Handles real human .io/.ldr files authored along either ±Z or ±X!
    Returns `(long_axis, front_sign)` where `centers[:, long_axis] * front_sign` is largest at the FRONT.
    """
    centers = mats[:, :3, 3]
    span = centers.max(axis=0) - centers.min(axis=0)
    long_axis = 0 if span[0] > span[2] * 1.15 else 2
    mid = 0.5 * (centers[:, long_axis].min() + centers[:, long_axis].max())

    # Use headlights (trans-clear/yellow) vs taillights (trans-red) to break front/rear sign unambiguously!
    hl_pos = [float(centers[i, long_axis]) for i, c in enumerate(colors) if c in (47, 46)]
    tl_pos = [float(centers[i, long_axis]) for i, c in enumerate(colors) if c == 36]
    if hl_pos and tl_pos:
        hl_m = float(np.mean(hl_pos))
        tl_m = float(np.mean(tl_pos))
        if abs(hl_m - tl_m) > 20.0:
            return long_axis, (-1.0 if hl_m < tl_m else 1.0)
    # Fallback: windscreen sits slightly forward of center on most cars (or default -Z)
    ws_pos = [float(centers[i, long_axis]) for i, n in enumerate(names) if n in WINDSCREEN_PARTS]
    if ws_pos:
        ws_m = float(np.mean(ws_pos))
        if abs(ws_m - mid) > 8.0:
            return long_axis, (-1.0 if ws_m < mid else 1.0)
    return long_axis, -1.0


def _detect_motif_idioms(parts: list[str], colors: list[int]) -> list[str]:
    ps = set(parts)
    cs = set(colors)
    idioms: list[str] = []
    if ps & CURVED_SLOPE_PARTS:
        idioms.append("curved_snot")
    if ps & CHEESE_PARTS:
        idioms.append("cheese_sculpt")
    if ps & WEDGE_TILE_PARTS:
        idioms.append("wedge_geometry")
    if "61409" in ps or "2412b" in ps:
        idioms.append("slotted_intake")
    if "24201" in ps:
        idioms.append("inverted_curve")
    if ps & CLIP_WING_PARTS:
        idioms.append("clip_bar_detail")
    if ps & EXHAUST_PARTS:
        idioms.append("round_exhaust")
    if cs & HEADLIGHT_COLORS:
        idioms.append("headlight_lens")
    if cs & TAILLIGHT_COLORS:
        idioms.append("taillight_lens")
    return idioms


def _classify_cluster(
    parts: list[str],
    colors: list[int],
    centers: np.ndarray,
    model_lo: np.ndarray,
    model_hi: np.ndarray,
    long_axis: int = 2,
    front_sign: float = -1.0,
) -> tuple[str, str] | None:
    """Classify a connected exterior SNOT/sculpted subassembly into (role, canonical_face)."""
    part_set = set(parts)
    color_set = set(colors)
    lat_axis = 2 if long_axis == 0 else 0
    span = np.maximum(model_hi - model_lo, 1.0)
    c_mean = centers.mean(axis=0)

    # Canonical progress from FRONT (0.0) to REAR (1.0) along longitudinal axis
    raw_long = (c_mean[long_axis] - model_lo[long_axis]) / span[long_axis]
    rel_front_to_rear = raw_long if front_sign < 0 else (1.0 - raw_long)
    rel_lat = (c_mean[lat_axis] - model_lo[lat_axis]) / span[lat_axis]
    rel_y = (c_mean[1] - model_lo[1]) / span[1]

    near_front = rel_front_to_rear < 0.25
    near_rear = rel_front_to_rear > 0.75
    near_side = abs(rel_lat - 0.5) > 0.27
    near_top = rel_y < 0.35

    has_head = bool(color_set & HEADLIGHT_COLORS)
    has_tail = bool(color_set & TAILLIGHT_COLORS)
    has_grille = bool(part_set & GRILLE_PARTS)
    has_exhaust = bool(part_set & EXHAUST_PARTS)
    has_clip = bool(part_set & CLIP_WING_PARTS)

    if near_front:
        if has_head and not has_tail:
            return ("headlight", "front")
        if has_grille or (part_set & SNOT_CARRIERS):
            return ("grille", "front")
        return ("fender_curve", "front")
    if near_rear:
        if has_tail:
            return ("taillight", "rear")
        if has_exhaust:
            return ("exhaust", "rear")
        if has_clip and near_top:
            return ("spoiler", "rear")
        return ("taillight", "rear")
    if near_side:
        face = "left" if rel_lat < 0.5 else "right"
        if part_set & SNOT_CARRIERS:
            return ("side_flank", face)
        return ("fender_curve", "up")
    if near_top and has_clip:
        return ("spoiler", "up")
    return None


def extract_motifs_from_loaded_model(
    data: dict[str, Any],
    source_name: str,
) -> list[HumanMotif]:
    """Extract all anchor-normalized connected SNOT exterior subassemblies from one loaded model."""
    pieces = data.get("pieces") or []
    if len(pieces) < 20:
        return []

    names = [part_id(x["part"]) for x in pieces]
    colors = [int(x["color"]) for x in pieces]
    mats = np.array([x["matrix"] for x in pieces], dtype=np.float64).reshape(-1, 4, 4)
    centers = mats[:, :3, 3]
    model_lo = centers.min(axis=0)
    model_hi = centers.max(axis=0)
    long_axis, front_sign = detect_model_canonical_axes(names, colors, mats)

    col_counts = Counter(c for c in colors if c not in NEUTRAL_TRIM and c not in LIGHT_COLORS and c != 40)
    primary_color = col_counts.most_common(1)[0][0] if col_counts else 15

    adj: dict[int, list[int]] = defaultdict(list)
    for edge in data.get("edges", []):
        a, b = int(edge[0]), int(edge[1])
        adj[a].append(b)
        adj[b].append(a)

    extracted: list[HumanMotif] = []
    visited_seeds: set[int] = set()
    for seed in range(len(pieces)):
        if seed in visited_seeds:
            continue
        if names[seed] not in SNOT_CARRIERS:
            continue
        cluster = [seed]
        seen = {seed}
        q = deque([(seed, 0)])
        while q and len(cluster) < 8:
            u, depth = q.popleft()
            if depth >= 2:
                continue
            for v in adj[u]:
                if v in seen:
                    continue
                pn = names[v]
                if np.linalg.norm(centers[v] - centers[seed]) > 65.0:
                    continue
                if pn in SCULPT_EXTERIOR or colors[v] in LIGHT_COLORS:
                    seen.add(v)
                    cluster.append(v)
                    q.append((v, depth + 1))

        if not (2 <= len(cluster) <= 8):
            continue
        c_parts = [names[i] for i in cluster]
        c_colors = [colors[i] for i in cluster]
        c_mats = mats[cluster]
        c_centers = centers[cluster]
        smooth_hits = sum(1 for pn in c_parts if pn in SCULPT_EXTERIOR)
        if smooth_hits == 0:
            continue

        cls = _classify_cluster(c_parts, c_colors, c_centers, model_lo, model_hi, long_axis, front_sign)
        if cls is None:
            continue
        role, face = cls

        # Transform every piece rigidly into the ANCHOR CARRIER'S EXACT LOCAL FRAME (`M_local[0] == I`)!
        anchor_m = c_mats[0]
        try:
            inv_anchor = np.linalg.inv(anchor_m)
        except np.linalg.LinAlgError:
            continue
        local_mats = np.einsum("ij,njk->nik", inv_anchor, c_mats)
        local_centers = local_mats[:, :3, 3]
        dims = (local_centers.max(axis=0) - local_centers.min(axis=0) + 20.0).tolist()
        if max(dims) > 130.0:
            continue

        motif_pieces = [
            MotifPiece(
                part=pn,
                color_role=_abstract_color(col, primary_color),
                matrix=m.ravel().tolist(),
            )
            for pn, col, m in zip(c_parts, c_colors, local_mats)
        ]
        canon = sorted(
            (mp.part, mp.color_role, round(mp.matrix[3], 0), round(mp.matrix[7], 0), round(mp.matrix[11], 0))
            for mp in motif_pieces
        )
        sig_hash = sha1(json.dumps([role, face, c_parts[0], canon]).encode()).hexdigest()[:12]
        idioms = _detect_motif_idioms(c_parts, c_colors)
        extracted.append(
            HumanMotif(
                motif_id=f"{role}_{face}_{sig_hash}",
                role=role,
                face=face,
                dims=dims,
                pieces=motif_pieces,
                snot_count=sum(1 for pn in c_parts if pn in SNOT_CARRIERS),
                smooth_ratio=smooth_hits / len(c_parts),
                signature=_compute_8x8_signature(local_centers, face),
                anchor_part=c_parts[0],
                idioms=idioms,
                anchor_relative=True,
                sources=[source_name],
                frequency=1,
            )
        )
        visited_seeds.add(seed)
    return extracted


def mine_motif_atlas(
    data_root: Path = DEFAULT_DATA,
    output_path: Path = DEFAULT_ATLAS_PATH,
    max_models: int = 400,
    exclude_terms: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Mine anchor-exact human SNOT + sculpted exterior subassemblies across the full human MOC corpus."""
    cars_dir = data_root / "MOC/cars8"
    paths = sorted(p for p in cars_dir.iterdir() if p.suffix.lower() in (".io", ".ldr", ".mpd")) if cars_dir.exists() else []
    ex_norm = tuple(re.sub(r"[^a-z0-9]", "", t.lower()) for t in exclude_terms if t)

    engine = BrickGenNative(use_studio=False)
    motifs_by_id: dict[str, HumanMotif] = {}
    scanned = 0
    used_models = 0
    try:
        for p in paths:
            if used_models >= max_models:
                break
            norm_name = re.sub(r"[^a-z0-9]", "", p.stem.lower())
            if any(t in norm_name for t in ex_norm):
                continue
            scanned += 1
            data = engine.load_model(p, check_overlaps=False)
            if not data.get("ok") or not data.get("pieces"):
                continue
            if not (110 <= len(data["pieces"]) <= 560):
                continue
            used_models += 1
            for m in extract_motifs_from_loaded_model(data, p.name):
                if m.motif_id in motifs_by_id:
                    existing = motifs_by_id[m.motif_id]
                    existing.frequency += 1
                    if p.name not in existing.sources and len(existing.sources) < 8:
                        existing.sources.append(p.name)
                else:
                    motifs_by_id[m.motif_id] = m
    finally:
        engine.close()

    by_role: dict[str, list[HumanMotif]] = defaultdict(list)
    for m in motifs_by_id.values():
        by_role[m.role].append(m)

    selected: list[HumanMotif] = []
    role_counts: dict[str, int] = {}
    for role, items in sorted(by_role.items()):
        # Prefer widely reused, standard-bracket, multi-piece curved/sculpted subassemblies!
        items.sort(
            key=lambda m: (
                0 if m.anchor_part in STANDARD_BRACKET_CARRIERS else 1,
                -m.frequency,
                -m.smooth_ratio,
                -len(m.pieces),
                m.motif_id,
            )
        )
        kept = items[:72]
        selected.extend(kept)
        role_counts[role] = len(kept)

    payload = {
        "scanned_models": scanned,
        "used_models": used_models,
        "total_unique_mined": len(motifs_by_id),
        "stored_motifs": len(selected),
        "role_counts": role_counts,
        "motifs": [m.to_dict() for m in selected],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2))
    return {k: v for k, v in payload.items() if k != "motifs"}


class MotifAtlas:
    """Fast anchor-aware geometric, carrier, and idiom retriever over mined human LEGO subassemblies."""

    def __init__(self, path: Path = DEFAULT_ATLAS_PATH, extra_motifs: list[HumanMotif] | None = None):
        self.path = path
        self.motifs: list[HumanMotif] = []
        if path.exists():
            data = json.loads(path.read_text())
            self.motifs = [HumanMotif.from_dict(m) for m in data.get("motifs", [])]
        if extra_motifs:
            self.add_motifs(extra_motifs, boost_frequency=12)

    def add_motifs(self, motifs: list[HumanMotif], *, boost_frequency: int = 8) -> None:
        """Inject motifs studied from a specific human reference MOC (prioritized during retrieval)."""
        existing_ids = {m.motif_id for m in self.motifs}
        for m in motifs:
            copy_m = HumanMotif(
                motif_id=m.motif_id,
                role=m.role,
                face=m.face,
                dims=list(m.dims),
                pieces=list(m.pieces),
                snot_count=m.snot_count,
                smooth_ratio=m.smooth_ratio,
                signature=list(m.signature),
                anchor_part=m.anchor_part,
                idioms=list(m.idioms),
                anchor_relative=m.anchor_relative,
                sources=list(m.sources),
                frequency=m.frequency + boost_frequency,
            )
            if copy_m.motif_id not in existing_ids:
                self.motifs.insert(0, copy_m)
                existing_ids.add(copy_m.motif_id)

    def query(
        self,
        role: str,
        face: str | None = None,
        max_dims: tuple[float, float, float] | None = None,
        target_sig: np.ndarray | None = None,
        anchor_parts: set[str] | None = None,
        prefer_idioms: set[str] | None = None,
        prefer_sources: set[str] | None = None,
        exclude_sources: tuple[str, ...] = (),
        limit: int = 10,
    ) -> list[HumanMotif]:
        ex_norm = tuple(re.sub(r"[^a-z0-9]", "", t.lower()) for t in exclude_sources if t)
        cands: list[HumanMotif] = []
        for m in self.motifs:
            if m.role != role:
                continue
            if face is not None and m.face != face:
                continue
            if anchor_parts is not None and m.anchor_part not in anchor_parts:
                continue
            if ex_norm and any(any(t in re.sub(r"[^a-z0-9]", "", s.lower()) for t in ex_norm) for s in m.sources):
                continue
            if max_dims is not None:
                mx, my, mz = max_dims
                if m.dims[0] > mx + 14.0 or m.dims[1] > my + 14.0 or m.dims[2] > mz + 14.0:
                    continue
            cands.append(m)
        if not cands:
            return []

        pref_i = prefer_idioms or set()
        pref_s = prefer_sources or set()

        def rank_key(m: HumanMotif) -> tuple[float, float, float, int]:
            src_bonus = 1.0 if (pref_s and any(s in pref_s for s in m.sources)) else 0.0
            idiom_hits = len(pref_i & set(m.idioms)) if pref_i else 0
            sim = 0.0
            if target_sig is not None and len(target_sig) == 64:
                ms = np.asarray(m.signature, dtype=np.float64)
                denom = float(np.linalg.norm(ms) * np.linalg.norm(target_sig))
                if denom > 1e-6:
                    sim = float(np.dot(ms, target_sig) / denom)
            return (-src_bonus, -(sim + 0.35 * idiom_hits), -m.smooth_ratio - 0.12 * min(m.frequency, 12), -len(m.pieces))

        cands.sort(key=rank_key)
        return cands[:limit]
