#!/usr/bin/env python3
"""Learned front-bumper graft: attach a donor bumper module to a target body.

The model ranks rigid placements driven by the bumper's real mount part; the native
engine verifies the whole module (overlaps/groups). No hard-coded mount rules: the
model chooses, the native engine certifies.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from brickgen.bumper_ranker import load as load_ranker
from car8.bumper_dataset import VOCAB_PATH, _bumper_indices, _features, _load, _mount, _primary
from brickgen.native import BrickGenNative
from moc_architect.motifs import detect_model_canonical_axes


def graft(target_path: Path, donor_path: Path, out: Path, ckpt: Path, topk: int = 48, max_hosts: int = 48, max_cand: int = 48, adopt_color: bool = True):
    model, st = load_ranker(ckpt)
    part_to_id = {p: i for i, p in enumerate(json.loads(VOCAB_PATH.read_text())["parts"])}
    eng = BrickGenNative(use_studio=True)
    target = _load(eng, target_path)
    donor = _load(eng, donor_path)
    target_module = set(_bumper_indices(target))
    donor_module = _bumper_indices(donor)
    mount = _mount(donor, donor_module)
    if mount is None:
        raise SystemExit("donor bumper has no body mount")
    body_idx = [i for i in range(len(target["names"])) if i not in target_module]

    all_lo = target["bb"][:, :3].min(0)
    all_hi = target["bb"][:, 3:].max(0)
    tm = target["bb"][sorted(target_module)] if target_module else target["bb"]
    tm_center = 0.5 * (tm[:, :3].min(0) + tm[:, 3:].max(0))
    body_bb = target["bb"][body_idx]
    body_lo, body_hi = body_bb[:, :3].min(0), body_bb[:, 3:].max(0)
    body_span = body_hi - body_lo
    long_axis = 0 if body_span[0] > body_span[2] * 1.15 else 2
    rel = tm_center[long_axis] - 0.5 * (all_lo[long_axis] + all_hi[long_axis])
    front_end = body_lo[long_axis] if rel < 0 else body_hi[long_axis]

    eng.reset()
    world = [eng.add(target["names"][i], target["colors"][i], target["mats"][i]) for i in body_idx]
    base = eng.check()
    host_rows = []
    for wi, i in enumerate(body_idx):
        c = 0.5 * (target["bb"][i][:3] + target["bb"][i][3:])
        d = abs(c[long_axis] - front_end)
        host_rows.append((d, wi))
    host_rows.sort()
    hosts = np.array([world[wi] for _, wi in host_rows[:max_hosts]], dtype=np.int32)
    mount_stem = donor["names"][mount]
    cand = eng.candidates(mount_stem, hosts=hosts, max_out=max_cand, filter_collisions=True)
    mats = cand.get("matrices")
    if mats is None or len(mats) == 0:
        raise SystemExit("no native mount candidates on the target body")

    module_color = _primary([donor["colors"][i] for i in donor_module])
    body_color = _primary([target["colors"][i] for i in body_idx])
    feats = []
    for k in range(len(mats)):
        f, _ = _features(donor, donor_module, mount, mats[k], np.concatenate([body_lo, body_hi]), int(cand["mates"][k]), module_color, body_color, part_to_id)
        feats.append(f)
    with torch.no_grad():
        valid, fit_pred, shift_logits = model(torch.tensor(feats, dtype=torch.float32))
        valid_p = torch.sigmoid(valid).numpy()
        fit_p = torch.clamp(fit_pred, 0.0, 1.0).numpy()
        shift_cls = shift_logits.argmax(-1).numpy()
    score = valid_p + 0.5 * fit_p
    order = np.argsort(-score)
    print(f"target body {len(body_idx)} parts | base groups={base.groups} overlaps={base.overlaps} | {len(mats)} candidates, best score={score[order[0]]:.3f} fit={fit_p[order[0]]:.3f}", flush=True)

    chosen = None
    for j in order[:topk]:
        cl = int(shift_cls[int(j)])
        dy, dz = (-8.0, 0.0, 8.0)[cl // 3], (-20.0, 0.0, 20.0)[cl % 3]
        T2 = np.eye(4)
        T2[1, 3] = dy
        T2[long_axis, 3] = dz
        T0 = mats[int(j)] @ np.linalg.inv(donor["mats"][mount])
        # Learned repair first; the unshifted transform is the fallback proposal.
        proposals = [T2 @ T0] if (dy or dz) else [T0]
        if dy or dz:
            proposals.append(T0)
        for T in proposals:
            added = []
            for i in donor_module:
                col = (body_color if adopt_color and donor["colors"][i] == module_color else donor["colors"][i])
                eng.add(donor["names"][i], col, T @ donor["mats"][i])
                added.append((donor["names"][i], col, T @ donor["mats"][i]))
            chk = eng.check()
            if chk.overlaps <= base.overlaps and chk.groups <= base.groups:
                chosen = (added, chk, float(score[int(j)]), dy, dz)
                break
            for _ in added:
                eng.pop()
        if chosen is not None:
            break

    if chosen is None:
        print("no learned placement attached the module", flush=True)
        return None
    added, chk, prob, dy, dz = chosen
    lines = [f"0 FILE {out.stem}", "0 Name: learned_bumper_graft", "0 Author: BrickMotion", ""]
    # Body parts first (from the original target, skipping its bumper), then the grafted module.
    for i in body_idx:
        m = target["mats"][i]
        vals = " ".join(f"{v:.6f}" for v in (m[0, 3], m[1, 3], m[2, 3], m[0, 0], m[0, 1], m[0, 2], m[1, 0], m[1, 1], m[1, 2], m[2, 0], m[2, 1], m[2, 2]))
        lines.append(f"1 {target['colors'][i]} {vals} {target['names'][i]}")
    for n, c, m in added:
        vals = " ".join(f"{v:.6f}" for v in (m[0, 3], m[1, 3], m[2, 3], m[0, 0], m[0, 1], m[0, 2], m[1, 0], m[1, 1], m[1, 2], m[2, 0], m[2, 1], m[2, 2]))
        lines.append(f"1 {c} {vals} {n}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    report = {"n_pieces": len(body_idx) + len(added), "overlaps": chk.overlaps, "groups": chk.groups,
              "stands": chk.stands, "unsupported": chk.unsupported, "score": prob, "repair_dy": dy, "repair_dz": dz}
    print(json.dumps(report, indent=2), flush=True)
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--target", type=Path, required=True)
    ap.add_argument("--donor", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ckpt", type=Path, default=Path(__file__).resolve().parents[2] / ".cache" / "brickgen" / "bumper_ranker.pt")
    ap.add_argument("--topk", type=int, default=48)
    ap.add_argument("--no-adopt-color", action="store_true")
    a = ap.parse_args()
    graft(a.target, a.donor, a.out, a.ckpt, a.topk, adopt_color=not a.no_adopt_color)


if __name__ == "__main__":
    main()
