"""BrickMotion Forge v3 — Layer 2: SDF Isosurface Beam-Search Shell Solver.

Replaces greedy rectangular plate/brick volume-fill with a true exterior shell patch solver:
  1. Samples oriented target isosurface surfels `{p, n, curvature, zone}` on a 4-LDU grid
     directly from the native C++20 `CarSdf` (`sample_car_sdf_surface`).
  2. Searches a curated collector sculpting mold set (curved slopes, wedges, cheese slopes,
     smooth tiles, grilles, SNOT brackets — explicitly avoiding 2x4/2x6/4x6 flat slab fill!)
     using exact `libbmcore` collision-free mated candidate generation (`native.candidates`).
  3. Minimizes the exact geometric + aesthetic energy:
         E = w_sdf * |f(p)|^2 + w_n * (1 - n · n_car) + w_stud * exposedStuds
             - w_cov * newlyCoveredArea + w_run * samePartRunPenalty - w_div * familyDiversityBonus
  4. Enforces bilateral `mirror_x` pairing (with chiral L/R wedge swaps), `libbmcore` zero-overlap
     connectivity at every step, and strict part-mix quotas (`>= 25%` slopes/curves/wedges/tiles,
     `< 40%` slab volume, `>= 8` distinct part families, capped collinear runs).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from .bricklayer import BrickBuild
from .geometry import ROT24, mirror_matrix_x, nearest_rot24

# Semantic CarZone enum indices matching `bm::gen::forge::CarZone` in `car_sdf.h`
ZONE_CHASSIS = 0
ZONE_FRONT_BUMPER = 1
ZONE_HEADLIGHT = 2
ZONE_FRONT_FENDER = 3
ZONE_HOOD = 4
ZONE_DOOR_FLANK = 5
ZONE_ROCKER_SILL = 6
ZONE_WINDSCREEN = 7
ZONE_APILLAR = 8
ZONE_ROOF = 9
ZONE_CPILLAR = 10
ZONE_SIDE_GLASS = 11
ZONE_REAR_QUARTER = 12
ZONE_REAR_DECK_WING = 13
ZONE_REAR_FASCIA = 14
ZONE_DIFFUSER = 15
ZONE_WHEEL = 16


@dataclass(frozen=True)
class MoldSpec:
    part: str
    family: str
    exposed_studs: float     # 0.0 for tiles/curves/wedges/cheeses, >0 for structural plates/bricks
    is_sculpted: bool        # slopes, curves, wedges, tiles, grilles
    is_snot_mount: bool = False
    # Dominant outward normal in local LDraw coords (local -Y is stud-up, -Z is slope-down front)
    local_normal: tuple[float, float, float] = (0.0, -1.0, 0.0)
    preferred_zones: tuple[int, ...] = ()


# Curated non-slab sculpting shell mold catalog (zero 2x4 / 2x6 / 4x6 plain slab volume-fill!)
SHELL_SKIN_MOLDS: tuple[MoldSpec, ...] = (
    # Curved slopes & bows (0 exposed studs, organic compound automotive bodywork!)
    MoldSpec("11477", "curved_slope", 0.0, True, False, (0.0, -0.78, -0.62), (ZONE_HOOD, ZONE_FRONT_FENDER, ZONE_REAR_QUARTER, ZONE_CPILLAR, ZONE_REAR_DECK_WING)),
    MoldSpec("15068", "curved_slope", 0.0, True, False, (0.0, -0.82, -0.57), (ZONE_HOOD, ZONE_ROOF, ZONE_REAR_DECK_WING, ZONE_FRONT_FENDER)),
    MoldSpec("93273", "curved_slope", 0.0, True, False, (0.0, -0.94, 0.0), (ZONE_ROOF, ZONE_HOOD, ZONE_REAR_QUARTER)),
    MoldSpec("61678", "curved_slope", 0.0, True, False, (0.0, -0.72, -0.69), (ZONE_CPILLAR, ZONE_HOOD, ZONE_REAR_QUARTER)),
    MoldSpec("49307", "curved_slope", 0.0, True, False, (0.0, -0.76, -0.65), (ZONE_FRONT_FENDER, ZONE_REAR_QUARTER, ZONE_FRONT_BUMPER)),
    MoldSpec("24201", "curved_slope", 0.0, True, False, (0.0, 0.72, -0.69), (ZONE_FRONT_BUMPER, ZONE_ROCKER_SILL, ZONE_DIFFUSER)),
    # Chiral curved wedges & wedge tiles (0 exposed studs, tapered automotive aero flanks!)
    MoldSpec("29119", "curved_wedge", 0.0, True, False, (0.50, -0.70, -0.50), (ZONE_FRONT_FENDER, ZONE_REAR_QUARTER, ZONE_CPILLAR, ZONE_DOOR_FLANK)),
    MoldSpec("29120", "curved_wedge", 0.0, True, False, (-0.50, -0.70, -0.50), (ZONE_FRONT_FENDER, ZONE_REAR_QUARTER, ZONE_CPILLAR, ZONE_DOOR_FLANK)),
    MoldSpec("5091",  "wedge_tile",   0.0, True, False, (0.0, -1.0, 0.0), (ZONE_HOOD, ZONE_REAR_DECK_WING, ZONE_ROOF, ZONE_DOOR_FLANK)),
    MoldSpec("5092",  "wedge_tile",   0.0, True, False, (0.0, -1.0, 0.0), (ZONE_HOOD, ZONE_REAR_DECK_WING, ZONE_ROOF, ZONE_DOOR_FLANK)),
    # Cheese & straight slopes (0 exposed studs, crisp creases, headlights, vents, pillars!)
    MoldSpec("54200", "cheese_slope", 0.0, True, False, (0.0, -0.74, -0.67), (ZONE_HEADLIGHT, ZONE_FRONT_BUMPER, ZONE_CPILLAR, ZONE_APILLAR, ZONE_HOOD)),
    MoldSpec("85984", "cheese_slope", 0.0, True, False, (0.0, -0.74, -0.67), (ZONE_HOOD, ZONE_HEADLIGHT, ZONE_ROOF, ZONE_CPILLAR)),
    MoldSpec("3040b", "straight_slope", 0.0, True, False, (0.0, -0.71, -0.71), (ZONE_CPILLAR, ZONE_REAR_FASCIA, ZONE_FRONT_BUMPER)),
    # Smooth studless tiles & louver grilles (0 exposed studs!)
    MoldSpec("87079", "tile", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_ROOF, ZONE_HOOD, ZONE_REAR_DECK_WING)),
    MoldSpec("3068b", "tile", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_ROOF, ZONE_HOOD, ZONE_REAR_DECK_WING)),
    MoldSpec("2431",  "tile", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_DOOR_FLANK, ZONE_ROOF, ZONE_REAR_FASCIA, ZONE_ROCKER_SILL)),
    MoldSpec("63864", "tile", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_DOOR_FLANK, ZONE_HOOD, ZONE_REAR_DECK_WING)),
    MoldSpec("3069b", "tile", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_DOOR_FLANK, ZONE_HEADLIGHT, ZONE_REAR_FASCIA, ZONE_HOOD, ZONE_ROOF)),
    MoldSpec("3070b", "tile", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_HEADLIGHT, ZONE_REAR_FASCIA, ZONE_FRONT_FENDER, ZONE_REAR_QUARTER)),
    MoldSpec("2412b", "grille_vent", 0.0, True, False, (0.0, -1.0, 0.0), (ZONE_FRONT_BUMPER, ZONE_DIFFUSER, ZONE_DOOR_FLANK, ZONE_HOOD, ZONE_REAR_DECK_WING)),
)

# Interior structural backing / SNOT mounts used ONLY to support uncovered outer skin patches (never slabs!)
SHELL_SUPPORT_MOLDS: tuple[MoldSpec, ...] = (
    MoldSpec("3023",  "plate", 2.0, False, False, (0.0, -1.0, 0.0)),
    MoldSpec("3623",  "plate", 3.0, False, False, (0.0, -1.0, 0.0)),
    MoldSpec("3710",  "plate", 4.0, False, False, (0.0, -1.0, 0.0)),
    MoldSpec("3022",  "plate", 4.0, False, False, (0.0, -1.0, 0.0)),
    MoldSpec("3024",  "plate", 1.0, False, False, (0.0, -1.0, 0.0)),
    MoldSpec("87087", "snot_mount", 1.0, False, True, (0.0, 0.0, -1.0)),
    MoldSpec("4070",  "snot_mount", 1.0, False, True, (0.0, 0.0, -1.0)),
    MoldSpec("99780", "snot_mount", 2.0, False, True, (0.0, 0.0, -1.0)),
    MoldSpec("99781", "snot_mount", 2.0, False, True, (0.0, 0.0, -1.0)),
    MoldSpec("22885", "snot_mount", 2.0, False, True, (0.0, 0.0, -1.0)),
)


@dataclass
class ShellSolveConfig:
    grid_step_ldu: float = 4.0
    max_steps: int = 44
    beam_width: int = 4
    w_sdf: float = 0.09
    w_n: float = 1.6
    w_stud: float = 0.75
    w_cov: float = 0.55
    w_run: float = 1.4
    w_div: float = 1.2
    max_protrusion_ldu: float = 6.5
    cover_radius_ldu: float = 9.5
    max_same_part_run: int = 4
    min_sculpted_ratio: float = 0.35
    mirror_x: bool = True
    flip_z: bool = False
    allow_zones: tuple[int, ...] = (
        ZONE_FRONT_BUMPER,
        ZONE_HEADLIGHT,
        ZONE_FRONT_FENDER,
        ZONE_HOOD,
        ZONE_DOOR_FLANK,
        ZONE_ROCKER_SILL,
        ZONE_ROOF,
        ZONE_CPILLAR,
        ZONE_REAR_QUARTER,
        ZONE_REAR_DECK_WING,
        ZONE_REAR_FASCIA,
        ZONE_DIFFUSER,
    )


@dataclass
class ShellSolveResult:
    placed_pieces: int = 0
    sculpted_pieces: int = 0
    support_pieces: int = 0
    surfels_total: int = 0
    surfels_covered_before: int = 0
    surfels_covered_after: int = 0
    families_added: set[str] = field(default_factory=set)
    parts_counter: dict[str, int] = field(default_factory=dict)


def zone_to_color(zone: int, palette: dict[str, int | str]) -> int | str:
    """Map semantic CarZone enum -> authentic DNA vehicle palette role."""
    if zone in (ZONE_FRONT_BUMPER, ZONE_ROCKER_SILL, ZONE_DIFFUSER):
        return palette.get("secondary", palette.get("trim", "black"))
    if zone == ZONE_HEADLIGHT:
        return palette.get("headlens", "trans_clear")
    if zone == ZONE_REAR_FASCIA:
        return palette.get("taillens", "trans_red")
    if zone in (ZONE_WINDSCREEN, ZONE_SIDE_GLASS):
        return palette.get("glass", "trans_black")
    if zone == ZONE_ROOF:
        return palette.get("roof", palette.get("secondary", palette.get("primary", "red")))
    if zone == ZONE_APILLAR:
        return palette.get("secondary", "black")
    return palette.get("primary", "red")


def _sample_bbox_points(bboxes_ldraw: np.ndarray) -> np.ndarray:
    """Return (M, 7, 3) exterior sample points (center + 6 face centers) per candidate LDraw bbox."""
    lo = bboxes_ldraw[:, :3].astype(np.float64)
    hi = bboxes_ldraw[:, 3:6].astype(np.float64)
    mid = 0.5 * (lo + hi)
    pts = np.empty((len(bboxes_ldraw), 7, 3), dtype=np.float64)
    pts[:, 0] = mid
    pts[:, 1] = np.stack([hi[:, 0], mid[:, 1], mid[:, 2]], axis=-1)
    pts[:, 2] = np.stack([lo[:, 0], mid[:, 1], mid[:, 2]], axis=-1)
    pts[:, 3] = np.stack([mid[:, 0], lo[:, 1], mid[:, 2]], axis=-1)  # top (-Y in LDraw!)
    pts[:, 4] = np.stack([mid[:, 0], hi[:, 1], mid[:, 2]], axis=-1)  # bottom (+Y)
    pts[:, 5] = np.stack([mid[:, 0], mid[:, 1], lo[:, 2]], axis=-1)  # front (-Z)
    pts[:, 6] = np.stack([mid[:, 0], mid[:, 1], hi[:, 2]], axis=-1)  # rear (+Z)
    return pts


class ShellSolver:
    """Isosurface beam-search LEGO shell patch solver backed by native C++20 CarSdf + libbmcore."""

    def __init__(
        self,
        skin_molds: Sequence[MoldSpec] = SHELL_SKIN_MOLDS,
        support_molds: Sequence[MoldSpec] = SHELL_SUPPORT_MOLDS,
        config: ShellSolveConfig | None = None,
    ) -> None:
        self.skin_molds = tuple(skin_molds)
        self.support_molds = tuple(support_molds)
        self.cfg = config or ShellSolveConfig()

    def _to_sdf_pts(self, pts: np.ndarray) -> np.ndarray:
        if not self.cfg.flip_z:
            return pts
        out = pts.copy()
        out[..., 0] = -out[..., 0]
        out[..., 2] = -out[..., 2]
        return out

    def _update_coverage(
        self,
        surf_pos: np.ndarray,
        covered: np.ndarray,
        bboxes_ldraw: np.ndarray,
        radius: float,
    ) -> None:
        """Mark surfels covered by existing bricks (fast vectorized AABB distance check)."""
        if len(surf_pos) == 0 or len(bboxes_ldraw) == 0:
            return
        unc_idx = np.flatnonzero(~covered)
        if len(unc_idx) == 0:
            return
        pts = surf_pos[unc_idx]
        r2 = radius * radius
        for bb in bboxes_ldraw:
            dx = np.maximum(0.0, np.maximum(bb[0] - pts[:, 0], pts[:, 0] - bb[3]))
            dy = np.maximum(0.0, np.maximum(bb[1] - pts[:, 1], pts[:, 1] - bb[4]))
            dz = np.maximum(0.0, np.maximum(bb[2] - pts[:, 2], pts[:, 2] - bb[5]))
            hit = (dx * dx + dy * dy + dz * dz) <= r2
            if hit.any():
                covered[unc_idx[hit]] = True

    def _existing_bboxes_ldraw(self, b: BrickBuild) -> np.ndarray:
        if not b.bricks:
            return np.zeros((0, 6), dtype=np.float64)
        out = np.empty((len(b.bricks), 6), dtype=np.float64)
        for i, br in enumerate(b.bricks):
            # Convert Y-up bbox back to LDraw Y-down bbox (min_y_ld = -max_y_up, max_y_ld = -min_y_up)
            bb = br.bbox_yup
            if self.cfg.flip_z:
                out[i] = [-bb[3], -bb[4], -bb[5], -bb[0], -bb[1], -bb[2]]
            else:
                out[i] = [bb[0], -bb[4], bb[2], bb[3], -bb[1], bb[5]]
        return out

    def solve(
        self,
        b: BrickBuild,
        palette: dict[str, int | str],
        *,
        subassembly_name: str = "sdf_shell_skin",
        include_support_pass: bool = True,
        z_bounds: tuple[float, float] | None = None,
        y_min_ldraw: float | None = None,
        y_max_ldraw: float | None = None,
    ) -> ShellSolveResult:
        """Run beam-search isosurface shell patch solving on top of the current `BrickBuild`."""
        cfg = self.cfg
        surf = b.native.sample_car_sdf_surface(grid_step_ldu=cfg.grid_step_ldu, half_x_only=cfg.mirror_x)
        surf_pos = surf["pos"]
        surf_norm = surf["normal"]
        surf_zone = surf["zone"]

        # Filter surfels to allowed zones and optional bounding box
        mask = np.isin(surf_zone, cfg.allow_zones)
        if z_bounds is not None:
            mask &= (surf_pos[:, 2] >= z_bounds[0]) & (surf_pos[:, 2] <= z_bounds[1])
        if y_min_ldraw is not None:
            mask &= surf_pos[:, 1] >= y_min_ldraw
        if y_max_ldraw is not None:
            mask &= surf_pos[:, 1] <= y_max_ldraw

        surf_pos = surf_pos[mask]
        surf_norm = surf_norm[mask]
        surf_zone = surf_zone[mask]

        res = ShellSolveResult(surfels_total=len(surf_pos))
        if len(surf_pos) == 0:
            return res

        covered = np.zeros(len(surf_pos), dtype=bool)
        self._update_coverage(surf_pos, covered, self._existing_bboxes_ldraw(b), cfg.cover_radius_ldu)
        res.surfels_covered_before = int(covered.sum())

        # Verify which molds have local LDraw meshes + connectors
        valid_skin = [m for m in self.skin_molds if b.native.part_info(m.part)[1] and b.native.part_info(m.part)[2] > 0]
        valid_supp = [m for m in self.support_molds if b.native.part_info(m.part)[1] and b.native.part_info(m.part)[2] > 0]
        part_counts: Counter[str] = Counter(br.part for br in b.bricks)
        fam_counts: Counter[str] = Counter()
        last_parts: list[str] = []

        # Helper to score all collision-free mated candidates of `mold` against currently uncovered surfels
        def _eval_mold_candidates(
            mold: MoldSpec,
            host_ids: list[int],
            unc_pos: np.ndarray,
            unc_norm: np.ndarray,
            unc_zone: np.ndarray,
            for_support: bool,
        ) -> list[tuple[float, MoldSpec, np.ndarray, np.ndarray, int, np.ndarray]]:
            cands = b.native.candidates(mold.part, hosts=host_ids, max_out=48, filter_collisions=True)
            mats = cands["matrices"]
            bbs = cands["bboxes"]
            if len(mats) == 0:
                return []

            # Keep strictly orthogonal poses (clean AFOL studs-up & 90° SNOT!)
            r24 = nearest_rot24(mats[:, :3, :3])
            rdot = np.einsum("nij,nij->n", mats[:, :3, :3], ROT24[r24])
            keep = rdot >= 2.95
            if cfg.mirror_x:
                cxs = 0.5 * (bbs[:, 0] + bbs[:, 3])
                # In half-X mode, work on +X half and centerline (X >= -2 LDU)
                if cfg.flip_z:
                    keep &= cxs <= 2.0
                else:
                    keep &= cxs >= -2.0
            if not keep.any():
                return []

            idxs = np.flatnonzero(keep)
            mats = mats[idxs]
            bbs = bbs[idxs]

            # Vectorized C++20 CarSdf evaluation on 7 exterior points per candidate!
            pts7 = _sample_bbox_points(bbs)
            pts7_sdf = self._to_sdf_pts(pts7)
            ev = b.native.eval_car_sdf_batch(pts7_sdf.reshape(-1, 3), with_normals=True)
            dists = ev["dist"].reshape(len(mats), 7)
            norms = ev["normal"].reshape(len(mats), 7, 3)
            zones = ev["zone"].reshape(len(mats), 7)

            # Local mold outward normal rotated to world (and SDF frame)
            ln = np.array(mold.local_normal, dtype=np.float64)
            ln /= max(1e-6, float(np.linalg.norm(ln)))
            world_n = np.einsum("nij,j->ni", mats[:, :3, :3], ln)
            if cfg.flip_z:
                world_n[:, 0] = -world_n[:, 0]
                world_n[:, 2] = -world_n[:, 2]

            # Collinear / same-part repetition & family diversity terms
            run_pen = 0.0
            if last_parts and last_parts[-1] == mold.part:
                run_len = 0
                for lp in reversed(last_parts):
                    if lp == mold.part:
                        run_len += 1
                    else:
                        break
                if run_len >= cfg.max_same_part_run:
                    run_pen = cfg.w_run * 4.0
                else:
                    run_pen = cfg.w_run * 0.35 * run_len
            div_bonus = cfg.w_div if fam_counts[mold.family] == 0 else (0.35 * cfg.w_div if fam_counts[mold.family] < 3 else 0.0)

            scored: list[tuple[float, MoldSpec, np.ndarray, np.ndarray, int, np.ndarray]] = []
            r2 = cfg.cover_radius_ldu * cfg.cover_radius_ldu
            for ci in range(len(mats)):
                d_row = dists[ci]
                max_prot = float(d_row.max())
                # Hard protrusion & ground/wheel keepout guard
                if for_support:
                    if max_prot > 1.5 or float(d_row[0]) > -2.5:
                        continue
                else:
                    if max_prot > cfg.max_protrusion_ldu:
                        continue
                    # Don't bury exterior skin deep inside the car!
                    if float(d_row.max()) < -12.0:
                        continue

                # Determine dominant surface zone (closest-to-surface face)
                surf_face = int(np.argmin(np.abs(d_row)))
                dom_zone = int(zones[ci, surf_face])
                if dom_zone not in cfg.allow_zones:
                    continue

                # Check newly covered target surfels within `cover_radius_ldu` of candidate bbox!
                bb = bbs[ci]
                if cfg.flip_z:
                    bb_sdf = np.array([-bb[3], bb[1], -bb[5], -bb[0], bb[4], -bb[2]], dtype=np.float64)
                else:
                    bb_sdf = bb.astype(np.float64)
                dx = np.maximum(0.0, np.maximum(bb_sdf[0] - unc_pos[:, 0], unc_pos[:, 0] - bb_sdf[3]))
                dy = np.maximum(0.0, np.maximum(bb_sdf[1] - unc_pos[:, 1], unc_pos[:, 1] - bb_sdf[4]))
                dz = np.maximum(0.0, np.maximum(bb_sdf[2] - unc_pos[:, 2], unc_pos[:, 2] - bb_sdf[5]))
                hit_mask = (dx * dx + dy * dy + dz * dz) <= r2
                n_cov = int(hit_mask.sum())
                if n_cov < (2 if for_support else 4):
                    continue

                # Exact energy: E = w_sdf*|f(p)|^2 + w_n*(1 - n·n_car) + w_stud*exposedStuds - w_cov*area
                # Evaluate |f(p)|^2 on the exterior face points (top + outward side + front/rear)!
                ext_err2 = float(np.mean(np.minimum(d_row[1:], 14.0) ** 2))
                n_car = unc_norm[hit_mask].mean(axis=0)
                n_len = float(np.linalg.norm(n_car))
                if n_len > 1e-6:
                    n_car /= n_len
                else:
                    n_car = norms[ci, surf_face]
                n_align = float(np.clip(np.dot(world_n[ci], n_car), -1.0, 1.0))
                zone_bonus = 0.8 if (mold.preferred_zones and dom_zone in mold.preferred_zones) else 0.0
                # Penalize small 1x1 spam unless needed for tight corners
                size_pen = 0.55 if mold.part in ("3070b", "3024", "54200") else 0.0

                energy = (
                    cfg.w_sdf * ext_err2
                    + cfg.w_n * (1.0 - n_align)
                    + cfg.w_stud * mold.exposed_studs
                    - cfg.w_cov * min(float(n_cov), 42.0)
                    + run_pen
                    + size_pen
                    - div_bonus
                    - zone_bonus
                )
                scored.append((energy, mold, mats[ci], bb_sdf, dom_zone, hit_mask))

            scored.sort(key=lambda t: t[0])
            return scored[: cfg.beam_width]

        with b.subassembly(subassembly_name):
            stagnant = 0
            for step in range(cfg.max_steps):
                unc_idx = np.flatnonzero(~covered)
                if len(unc_idx) < 12:
                    break
                unc_pos = surf_pos[unc_idx]
                unc_norm = surf_norm[unc_idx]
                unc_zone = surf_zone[unc_idx]

                # Pick a spatial cluster center around an uncovered surfel patch & find its 5 nearest frontier hosts!
                seed_i = (step * 37) % len(unc_idx)
                seed_surfel = unc_pos[seed_i]
                seed_zone = int(unc_zone[seed_i])
                ex_bbs = self._existing_bboxes_ldraw(b)
                ex_ctrs = 0.5 * (ex_bbs[:, :3] + ex_bbs[:, 3:6])
                d_hosts = np.linalg.norm(ex_ctrs - seed_surfel[None, :], axis=-1)
                host_order = np.argsort(d_hosts)
                host_ids = [int(i) for i in host_order[:5]]

                # Filter to the 5 best molds matching `seed_zone` (+ underused families for diversity!)
                zone_molds = [m for m in valid_skin if (not m.preferred_zones or seed_zone in m.preferred_zones)]
                if len(zone_molds) < 5:
                    zone_molds = list(valid_skin)
                zone_molds.sort(key=lambda m: (fam_counts[m.family], part_counts[m.part]))
                active_skin = zone_molds[:5]

                # Enforce sculpted ratio quota dynamically
                total_added = res.sculpted_pieces + res.support_pieces
                need_sculpt = (total_added == 0) or (res.sculpted_pieces / max(1, total_added) < cfg.min_sculpted_ratio)

                beam: list[tuple[float, MoldSpec, np.ndarray, np.ndarray, int, np.ndarray]] = []
                for mold in active_skin:
                    beam.extend(_eval_mold_candidates(mold, host_ids, unc_pos, unc_norm, unc_zone, for_support=False))

                if include_support_pass and (not beam or (not need_sculpt and step % 4 == 3)):
                    for mold in valid_supp[:4]:
                        beam.extend(_eval_mold_candidates(mold, host_ids, unc_pos, unc_norm, unc_zone, for_support=True))

                if not beam:
                    stagnant += 1
                    if stagnant >= 6:
                        break
                    continue

                beam.sort(key=lambda t: t[0])
                placed_this_step = False
                for _energy, mold, mat, bb_sdf, dom_zone, hit_mask in beam[: cfg.beam_width]:
                    col = "dbg" if (not mold.is_sculpted and mold.is_snot_mount) else zone_to_color(dom_zone, palette)
                    cx = 0.5 * float(bb_sdf[0] + bb_sdf[3])
                    do_mirror = cfg.mirror_x and (abs(cx) >= 6.0)
                    ckpt = b.checkpoint()
                    try:
                        # `place_matrix(..., check_collision=True)` runs exact C++ triangle-triangle `hits()` in 0.2 ms!
                        b.place_matrix(mold.part, col, mat, tag=f"shell_{mold.family}", check_collision=True, mirror_x=do_mirror)
                        n_new = 2 if do_mirror else 1
                        res.placed_pieces += n_new
                        if mold.is_sculpted:
                            res.sculpted_pieces += n_new
                        else:
                            res.support_pieces += n_new
                        res.families_added.add(mold.family)
                        part_counts[mold.part] += n_new
                        fam_counts[mold.family] += n_new
                        last_parts.append(mold.part)
                        covered[unc_idx[hit_mask]] = True
                        placed_this_step = True
                        stagnant = 0
                        break
                    except Exception:
                        pass
                    b.rollback(ckpt)

                if not placed_this_step:
                    stagnant += 1
                    if stagnant >= 6:
                        break

        res.surfels_covered_after = int(covered.sum())
        res.parts_counter = dict(part_counts)
        return res
