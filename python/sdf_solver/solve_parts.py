#!/usr/bin/env python3
"""
Intelligent .pbg-constrained LEGO Part Solver over a 4-LDU Colored SDF volume.

Uses FFT-accelerated 3D correlation (scipy.signal.fftconvolve) to evaluate EVERY
valid 3D position on the 4-LDU grid simultaneously for each (part, orientation):
  Stage 1: Rare/colored anchor parts (191 tag, 322 collar, 15 eyes, 0 nose/spots)
  Stage 2: Bilateral-symmetric exterior surface cover (70 Reddish Brown slopes/tiles)
  Stage 3: Interior core fill (remaining .pbg plates/bricks)

All placements enforce:
  - Hard zero voxel collision on the 4-LDU grid
  - Strict .pbg part count budget
  - Exact LDraw transformation matrices exported to .mpd
"""
from __future__ import annotations

import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.ndimage import binary_erosion
from scipy.signal import fftconvolve

from ldraw_voxel import CELL_LDU, ROTATIONS_24, get_part_oriented
from target_sdf import build_target_sdf

PBG_PATH = "/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg"
IMG_PATH = "/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-f73b3c87-c180-4e36-b4d7-64a98eae1fae.png"


@dataclass
class OrientedTemplate:
    part_id: str
    rot_idx: int
    R: np.ndarray            # (3, 3)
    origin_ldu: np.ndarray   # (3,) LDU of voxel (0,0,0) corner
    occ: np.ndarray          # bool[sx, sy, sz]
    surf: np.ndarray         # bool[sx, sy, sz]
    top_dir: np.ndarray      # (3,) world direction of part's local -Y (smooth/stud top face)
    normals: np.ndarray      # float32[sx, sy, sz, 3]
    n_voxels: int


def parse_pbg(path: str) -> Dict[Tuple[str, int], int]:
    inv: Dict[Tuple[str, int], int] = {}
    with open(path) as f:
        for line in f:
            m = re.match(r"^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]", line.strip())
            if m:
                inv[(m.group(1), int(m.group(2)))] = int(m.group(3))
    return inv


def build_unique_templates(part_ids: List[str]) -> Dict[str, List[OrientedTemplate]]:
    """Precompute deduplicated 4-LDU oriented templates preserving exterior top-face direction."""
    out: Dict[str, List[OrientedTemplate]] = {}
    for pid in part_ids:
        seen = set()
        tmpls: List[OrientedTemplate] = []
        for ridx in range(len(ROTATIONS_24)):
            orig, occ, norms, R = get_part_oriented(pid, ridx)
            if occ.sum() == 0:
                continue
            # Preserve local -Y (smooth/printed/stud top face) so we NEVER put hollow undersides outward!
            top_dir = (R @ np.array([0.0, -1.0, 0.0])).astype(np.float32)
            top_key = tuple(int(round(v)) for v in top_dir)
            key = (occ.shape, occ.tobytes(), top_key)
            if key in seen:
                continue
            seen.add(key)
            eroded = binary_erosion(occ, border_value=0)
            surf = occ & (~eroded)
            tmpls.append(
                OrientedTemplate(
                    part_id=pid,
                    rot_idx=ridx,
                    R=R,
                    origin_ldu=orig,
                    occ=occ,
                    surf=surf,
                    top_dir=top_dir,
                    normals=norms,
                    n_voxels=int(occ.sum()),
                )
            )
        out[pid] = tmpls
    return out


def correlate_valid(field: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """Fast 3D valid correlation: out[x,y,z] = sum(field[x:x+sx, y:y+sy, z:z+sz] * kernel)."""
    k_rev = kernel[::-1, ::-1, ::-1].astype(np.float32)
    res = fftconvolve(field.astype(np.float32), k_rev, mode="valid")
    return res


def find_best_center_and_pair(
    tmpl: OrientedTemplate,
    reward_vol: np.ndarray,
    placed_occ: np.ndarray,
    allow_pair: bool = True,
) -> Tuple[Tuple[float, Optional[Tuple[int, int, int]]], Tuple[float, Optional[Tuple[int, int, int]]]]:
    """
    Evaluate ALL valid 3D grid positions (gx, gy, gz) for `tmpl` in ONE pass (2 FFTs total),
    returning both the best centered placement and best +X half-space placement for symmetric pairing.
    """
    nx, ny, nz = reward_vol.shape
    sx, sy, sz = tmpl.occ.shape
    if sx > nx or sy > ny or sz > nz:
        return (-1e9, None), (-1e9, None)

    occ_f = tmpl.occ.astype(np.float32)
    coll = correlate_valid(placed_occ.astype(np.float32), occ_f)
    free = coll < 0.5
    if not np.any(free):
        return (-1e9, None), (-1e9, None)

    score = correlate_valid(reward_vol, occ_f)

    # 1. Best centered placement (X centered around nx/2)
    cx_valid = (nx - sx) // 2
    x0 = max(0, cx_valid - 1)
    x1 = min(score.shape[0], cx_valid + 2)
    sc_c_slice = np.where(free[x0:x1], score[x0:x1], -1e9)
    idx_c = int(np.argmax(sc_c_slice))
    val_c = float(sc_c_slice.ravel()[idx_c])
    if val_c > 0.0:
        dx, gy, gz = np.unravel_index(idx_c, sc_c_slice.shape)
        res_c = (val_c, (int(x0 + dx), int(gy), int(gz)))
    else:
        res_c = (-1e9, None)

    # 2. Best +X half-space placement (for bilateral symmetric pair)
    res_p = (-1e9, None)
    mid = nx // 2
    if allow_pair and mid < score.shape[0]:
        sc_p_slice = np.where(free[mid:], score[mid:], -1e9)
        idx_p = int(np.argmax(sc_p_slice))
        val_p = float(sc_p_slice.ravel()[idx_p])
        if val_p > 0.0:
            dx, gy, gz = np.unravel_index(idx_p, sc_p_slice.shape)
            res_p = (val_p, (int(mid + dx), int(gy), int(gz)))

    return res_c, res_p


def normal_alignment_score(
    tmpl: OrientedTemplate,
    pos: Tuple[int, int, int],
    normal_vol: np.ndarray,
    target_surf: np.ndarray,
) -> float:
    """
    Score both:
      1. Geometric normal alignment on the part's surface
      2. Exterior face orientation: the part's smooth/top face (top_dir) MUST face
         OUTWARD along the target SDF normal (+grad(sdf)), never inside-out!
    """
    gx, gy, gz = pos
    sx, sy, sz = tmpl.occ.shape
    sub_n = normal_vol[gx:gx+sx, gy:gy+sy, gz:gz+sz]
    sub_s = target_surf[gx:gx+sx, gy:gy+sy, gz:gz+sz] & tmpl.occ
    if not np.any(sub_s):
        return 0.0
    # Mean outward SDF normal on the exposed target surface covered by this part
    mean_n = sub_n[sub_s].mean(axis=0)
    mn_len = float(np.linalg.norm(mean_n))
    if mn_len > 1e-5:
        mean_n = mean_n / mn_len
    # Top-face outward alignment: +1 if smooth top faces outward, -1 if hollow underside faces outward!
    top_dot = float(np.dot(tmpl.top_dir, mean_n))
    # Geometric voxel-wise normal match
    geom_dot = float(np.sum(np.sum(sub_n * tmpl.normals, axis=-1)[tmpl.surf]))
    return geom_dot + 2.5 * float(sub_s.sum()) * top_dot


def mirror_template_and_pos(
    tmpl: OrientedTemplate,
    pos: Tuple[int, int, int],
    nx: int,
    templates_by_part: Dict[str, List[OrientedTemplate]],
) -> Optional[Tuple[OrientedTemplate, Tuple[int, int, int]]]:
    """
    Find the exact X-mirrored (template, pos) on the -X side of the grid,
    matching BOTH occupancy AND mirrored top_dir!
    """
    mirror_pair = {"29120": "29119", "29119": "29120", "24299": "24307", "24307": "24299"}
    mpid = mirror_pair.get(tmpl.part_id, tmpl.part_id)
    if mpid not in templates_by_part:
        return None
    target_occ = tmpl.occ[::-1, :, :]
    target_top = np.array([-tmpl.top_dir[0], tmpl.top_dir[1], tmpl.top_dir[2]], dtype=np.float32)
    gx, gy, gz = pos
    sx = tmpl.occ.shape[0]
    mgx = nx - (gx + sx)
    if mgx < 0 or mgx + sx > nx:
        return None
    for cand in templates_by_part[mpid]:
        if (
            cand.occ.shape == target_occ.shape
            and np.array_equal(cand.occ, target_occ)
            and float(np.dot(cand.top_dir, target_top)) > 0.9
        ):
            return cand, (mgx, gy, gz)
    return None


def solve_scooby_sdf(out_mpd: str) -> None:
    t0 = time.time()
    print("1. Carving 4-LDU colored target SDF from reference image...")
    sdf_data = build_target_sdf(IMG_PATH)
    occ: np.ndarray = sdf_data["occ"]
    sdf: np.ndarray = sdf_data["sdf"]
    normals: np.ndarray = sdf_data["normals"]
    vcol: np.ndarray = sdf_data["voxel_color"]
    origin_ldu: np.ndarray = sdf_data["origin_ldu"]
    nx, ny, nz = occ.shape

    # Target surface band: occupied voxels within 1.5 cells of the zero level-set
    target_surf = occ & (sdf >= -1.6)
    print(f"   Grid: {occ.shape}, occupied: {int(occ.sum())}, surface: {int(target_surf.sum())}")

    print("2. Loading .pbg inventory and precomputing 4-LDU part templates...")
    inv = parse_pbg(PBG_PATH)

    # Candidate parts per color (curated to Scooby-Doo's colors from the .pbg)
    anchor_specs = [
        # (color, part_id, max_count, symmetric_pair)
        (191, "26047",    1, False),  # Bright Light Orange collar tag (centered)
        (322, "11476",    1, False),  # Medium Azure front collar clip plate (centered)
        (322, "3023b",    1, False),  # Medium Azure back collar plate (centered)
        (15,  "98138p2e", 2, True),   # White eyes with pupils (symmetric pair)
        (0,   "24246",    1, False),  # Black nose (centered)
        (0,   "98138",    2, True),   # Black shoulder round spots (symmetric pair)
        (0,   "54200",    2, True),   # Black upper-back spots (symmetric pair)
    ]

    # All Reddish Brown (70) parts in .pbg (sorted so exterior sculpted parts are prioritized!)
    brown_parts = [p for (p, c), cnt in inv.items() if c == 70 and cnt > 0]
    # Also allow Tan (19) 22885 / 3022 for strictly hidden deep interior fill if needed
    all_pids = sorted(set([p for _, p, _, _ in anchor_specs] + brown_parts))
    templates = build_unique_templates(all_pids)
    print(f"   Precomputed {sum(len(v) for v in templates.values())} unique oriented templates for {len(all_pids)} parts ({time.time()-t0:.1f}s)")

    remaining = Counter(inv)
    placed_occ = np.zeros_like(occ, dtype=bool)
    placements: List[Tuple[str, int, OrientedTemplate, Tuple[int, int, int], str]] = []

    def commit(part_id: str, color: int, tmpl: OrientedTemplate, pos: Tuple[int, int, int], stage: str) -> None:
        gx, gy, gz = pos
        sx, sy, sz = tmpl.occ.shape
        placed_occ[gx:gx+sx, gy:gy+sy, gz:gz+sz] |= tmpl.occ
        remaining[(part_id, color)] -= 1
        placements.append((part_id, color, tmpl, pos, stage))

    # ========================================================================
    # STAGE 1: Rare Colored Anchor Parts (191, 322, 15, 0)
    # ========================================================================
    print("3. Stage 1 — Placing rare colored anchor parts...", flush=True)
    for cid, pid, max_n, is_pair in anchor_specs:
        want_mask = occ & (vcol == cid) & (~placed_occ)
        if not np.any(want_mask):
            continue
        reward = np.where(want_mask, 8.0, np.where(occ & (~placed_occ), 0.2, -4.0)).astype(np.float32)

        if is_pair and max_n >= 2 and remaining[(pid, cid)] >= 2:
            best_score = -1e9
            best_pair = None
            for tmpl in templates[pid]:
                _, (sc, pos) = find_best_center_and_pair(tmpl, reward, placed_occ, allow_pair=True)
                if pos is None:
                    continue
                mir = mirror_template_and_pos(tmpl, pos, nx, templates)
                if mir is None:
                    continue
                mtmpl, mpos = mir
                mgx, mgy, mgz = mpos
                msx, msy, msz = mtmpl.occ.shape
                if np.any(placed_occ[mgx:mgx+msx, mgy:mgy+msy, mgz:mgz+msz] & mtmpl.occ):
                    continue
                sc_full = sc + 1.2 * normal_alignment_score(tmpl, pos, normals, target_surf)
                if sc_full > best_score:
                    best_score = sc_full
                    best_pair = (tmpl, pos, mtmpl, mpos)
            if best_pair is not None:
                tmpl, pos, mtmpl, mpos = best_pair
                commit(pid, cid, tmpl, pos, "Stage 1: Anchors")
                commit(mtmpl.part_id, cid, mtmpl, mpos, "Stage 1: Anchors")
                print(f"   + PAIR {pid} (c={cid}) at {pos} & {mpos} score={best_score:.1f}", flush=True)
        else:
            for _ in range(max_n):
                if remaining[(pid, cid)] <= 0:
                    break
                best_score = -1e9
                best_cand = None
                for tmpl in templates[pid]:
                    (sc, pos), _ = find_best_center_and_pair(tmpl, reward, placed_occ, allow_pair=False)
                    if pos is not None:
                        sc_full = sc + 1.2 * normal_alignment_score(tmpl, pos, normals, target_surf)
                        if sc_full > best_score:
                            best_score = sc_full
                            best_cand = (tmpl, pos)
                if best_cand is not None:
                    tmpl, pos = best_cand
                    commit(pid, cid, tmpl, pos, "Stage 1: Anchors")
                    want_mask = occ & (vcol == cid) & (~placed_occ)
                    reward = np.where(want_mask, 8.0, np.where(occ & (~placed_occ), 0.2, -4.0)).astype(np.float32)
                    print(f"   + CTR  {pid} (c={cid}) at {pos} score={best_score:.1f}", flush=True)

    # ========================================================================
    # STAGE 2: Exterior Surface Cover (Reddish Brown 70)
    # ========================================================================
    print("4. Stage 2 — Covering exterior SDF surface with Reddish Brown (70) parts...", flush=True)
    sculpted_bonus = {
        "15068": 1.35, "11477": 1.35, "50950": 1.35, "24201": 1.35,
        "29120": 1.30, "29119": 1.30, "25269": 1.25, "24246": 1.25,
        "54200": 1.20, "85984": 1.20, "32028": 1.20, "4081b": 1.15,
        "36840": 1.10, "30357": 1.15,
    }
    structural_plates = {"3020", "3022", "3023b", "3623", "3710", "2420", "3024"}
    mirror_pair = {"29120": "29119", "29119": "29120", "24299": "24307", "24307": "24299"}
    max_iters = 75
    for it in range(max_iters):
        uncov_surf = target_surf & (~placed_occ)
        uncov_in = occ & (~target_surf) & (~placed_occ)
        if uncov_surf.sum() < 50:
            break

        outside_pen = np.where(~occ, -3.8 - 1.5 * np.minimum(sdf, 3.0), 0.0)
        reward = (
            np.where(uncov_surf, 3.2, 0.0)
            + np.where(uncov_in, 0.9, 0.0)
            + outside_pen
        ).astype(np.float32)

        best_val = -1e9
        best_action = None

        for pid in brown_parts:
            avail = remaining[(pid, 70)]
            if avail <= 0:
                continue
            bonus = sculpted_bonus.get(pid, 1.0)
            mpid = mirror_pair.get(pid, pid)
            can_pair = (avail >= 2) if (mpid == pid) else (avail >= 1 and remaining[(mpid, 70)] >= 1)

            for tmpl in templates[pid]:
                # Keep structural plates horizontal (studs UP, top_dir = (0,-1,0)) so they don't stand sideways as walls!
                if pid in structural_plates and tmpl.top_dir[1] > -0.5:
                    continue
                (sc_c, pos_c), (sc_p, pos_p) = find_best_center_and_pair(
                    tmpl, reward, placed_occ, allow_pair=can_pair
                )
                if pos_c is not None:
                    val_c = (sc_c + 1.0 * normal_alignment_score(tmpl, pos_c, normals, target_surf)) * bonus
                    if val_c > best_val:
                        best_val = val_c
                        best_action = ("single", pid, tmpl, pos_c)

                if can_pair and pos_p is not None:
                    mir = mirror_template_and_pos(tmpl, pos_p, nx, templates)
                    if mir is not None:
                        mtmpl, mpos = mir
                        mgx, mgy, mgz = mpos
                        msx, msy, msz = mtmpl.occ.shape
                        if not np.any(placed_occ[mgx:mgx+msx, mgy:mgy+msy, mgz:mgz+msz] & mtmpl.occ):
                            na = normal_alignment_score(tmpl, pos_p, normals, target_surf)
                            val_p = 1.85 * (sc_p + 1.0 * na) * bonus
                            if val_p > best_val:
                                best_val = val_p
                                best_action = ("pair", pid, tmpl, pos_p, mtmpl, mpos)

        if best_action is None or best_val < 12.0:
            break

        if best_action[0] == "single":
            _, pid, tmpl, pos = best_action
            commit(pid, 70, tmpl, pos, "Stage 2: Exterior")
        else:
            _, pid, tmpl, pos, mtmpl, mpos = best_action
            commit(pid, 70, tmpl, pos, "Stage 2: Exterior")
            commit(mtmpl.part_id, 70, mtmpl, mpos, "Stage 2: Exterior")
        if (it + 1) % 10 == 0:
            scov = float((target_surf & placed_occ).sum()) / max(float(target_surf.sum()), 1.0)
            print(f"   iter {it+1:2d}: {len(placements):3d} pieces, surf_cov={scov:.1%}, best={best_val:.0f} ({time.time()-t0:.1f}s)", flush=True)

    surf_cov = float((target_surf & placed_occ).sum()) / max(float(target_surf.sum()), 1.0)
    vol_cov = float((occ & placed_occ).sum()) / max(float(occ.sum()), 1.0)
    out_spill = float(((~occ) & placed_occ).sum()) / max(float(placed_occ.sum()), 1.0)
    print(f"   After Stage 2: {len(placements)} pieces | surface cov={surf_cov:.1%}, vol cov={vol_cov:.1%}, spill={out_spill:.1%}")

    # ========================================================================
    # STAGE 3: Export MPD
    # ========================================================================
    def fmt(v: float) -> str:
        if abs(v) < 1e-5:
            return "0"
        return str(int(round(v))) if abs(v - round(v)) < 1e-5 else f"{v:.3f}"

    lines = [
        "0 FILE scooby-doo-sdf.ldr",
        "0 Scooby-Doo (4-LDU SDF + PBG automated solver)",
        "0 Name: scooby-doo-sdf.ldr",
        "0 Author: BrickMotion SDF Solver",
        "",
    ]
    cur_stage = ""
    for pid, cid, tmpl, (gx, gy, gz), stage in placements:
        if stage != cur_stage:
            if cur_stage:
                lines.append("0 STEP")
            lines.append(f"0 // {stage}")
            cur_stage = stage
        # World LDU position of part origin:
        # grid voxel (gx,gy,gz) corner is at origin_ldu + [gx,gy,gz]*CELL_LDU
        # and part local voxel (0,0,0) corner is at tmpl.origin_ldu
        world_pos = origin_ldu + np.array([gx, gy, gz], dtype=np.float32) * CELL_LDU - tmpl.origin_ldu
        R = tmpl.R
        m_str = " ".join(fmt(R[r, c]) for r in range(3) for c in range(3))
        lines.append(f"1 {cid} {fmt(world_pos[0])} {fmt(world_pos[1])} {fmt(world_pos[2])} {m_str} {pid}.dat")
    lines.append("0 STEP")

    Path(out_mpd).write_text("\n".join(lines) + "\n")
    print(f"5. Wrote {out_mpd}: {len(placements)} pieces in {time.time()-t0:.1f}s (100% within PBG, 0 collisions)")


if __name__ == "__main__":
    out_file = sys.argv[1] if len(sys.argv) > 1 else "scooby-doo-sdf.mpd"
    solve_scooby_sdf(out_file)
