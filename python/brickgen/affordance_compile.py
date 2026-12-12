#!/usr/bin/env python3
"""Search real LDraw placements for a measured surface target or an experimental label."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path

import numpy as np

from moc_architect.catalog import PartCatalog
from brickgen.affordance import CAPABILITIES, Phi, classify, mesh_volume
from brickgen.affordance_experiments import (
    DEFAULT_OUT, DEFAULT_PARTS, EXPERIMENT_SCHEMA, _local_tris, _world, placement_features, shape_features,
)
from brickgen.native import BrickGenNative

CKPT = DEFAULT_OUT / "affordance_net.pt"

INTENTS = {
    "surface_inverter": "down-facing area dominates the measured change",
    "plane_raiser": "raise the top without adding deck area",
    "flank_widener": "side-facing area dominates the measured change",
    "length_extender": "increase longitudinal span",
    "deck_builder": "up-facing area dominates the measured change",
    "end_facer": "front or rear-facing area dominates the measured change",
}


def load_model(ckpt: Path = CKPT):
    import torch
    from brickgen.affordance_net import AffordanceNet

    st = torch.load(ckpt, map_location="cpu", weights_only=True)
    if st.get("schema") != EXPERIMENT_SCHEMA or st.get("caps") != CAPABILITIES:
        raise ValueError("Checkpoint labels differ from the current measurements. Use --target for deterministic search.")
    model = AffordanceNet(st["n_in"], n_out=len(CAPABILITIES))
    model.load_state_dict(st["state"])
    model.eval()
    return model, st["caps"]


def compile_intent(intent: str, host: str, out: Path, ckpt: Path = CKPT, pool: list[str] | None = None):
    model, caps = load_model(ckpt)
    if intent not in caps:
        raise SystemExit(f"unknown intent {intent}; choose from {caps}")
    idx = caps.index(intent)
    with closing(BrickGenNative(use_studio=True)) as eng:
        return _compile_label(intent, host, out, pool if pool is not None else DEFAULT_PARTS, model, idx, eng)


def _compile_label(intent, host, out, pool, model, idx, eng):
    import torch

    catalog = PartCatalog(engine=eng)

    lb = catalog.local_bbox(host)
    host_pose = np.eye(4)
    host_pose[0, 3] = -0.5 * (lb[0] + lb[3])
    host_pose[2, 3] = -0.5 * (lb[2] + lb[5])
    host_pose[1, 3] = -float(lb[4])
    host_local = _local_tris(catalog, host)
    if host_local is None:
        raise SystemExit(f"no geometry for host {host}")
    host_tris = _world(host_local, host_pose)
    base = Phi(host_tris, groups=1, overlaps=0)
    host_feat = shape_features(catalog, host)
    ctx = base.vector()

    scored = []
    for cand in pool:
        if cand == host:
            continue
        cl = _local_tris(catalog, cand)
        if cl is None:
            continue
        eng.reset()
        eng.add(host, 0, host_pose)
        got = eng.candidates(cand, hosts=None, max_out=6, filter_collisions=True)
        mats = got.get("matrices")
        if mats is None or len(mats) == 0:
            continue
        cf = shape_features(catalog, cand)
        x = np.stack([placement_features(cf, host_feat, ctx, host_pose, mat) for mat in mats])
        with torch.no_grad():
            probs = torch.sigmoid(model(torch.from_numpy(x))).numpy()
        scored.extend((float(prob), cand, mat) for prob, mat in zip(probs[:, idx], mats))

    scored.sort(key=lambda t: -t[0])

    chosen = None
    for prob, cand, mat in scored:
        candidate = _world(_local_tris(catalog, cand), mat)
        together = np.concatenate([host_tris, candidate], axis=0)
        eng.reset()
        eng.add(host, 0, host_pose)
        eng.add(cand, 0, mat)
        chk = eng.check()
        after = Phi(together, groups=chk.groups, overlaps=chk.overlaps)
        actual = classify(base, after, cand_volume=mesh_volume(_local_tris(catalog, cand)))
        if chk.pieces != 2 or chk.overlaps != 0 or chk.groups != 1 or actual[intent] < 0.5:
            continue
        chosen = {
            "part": cand, "predicted": round(prob, 3), "verified": True,
            "pose": mat.tolist(), "overlaps": chk.overlaps, "groups": chk.groups,
        }
        break

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"intent": intent, "meaning": INTENTS[intent], "host": host,
                               "candidates_scored": len(scored), "chosen": chosen}, indent=2))
    print(json.dumps({"intent": intent, "host": host, "scored": len(scored), "chosen": chosen}, indent=2))
    return chosen


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--target", type=Path, help="JSON surface target with view, depth, window and minimum patch area")
    mode.add_argument("--intent", choices=sorted(INTENTS), help="Experimental label with a matching checkpoint")
    seed = ap.add_mutually_exclusive_group()
    seed.add_argument("--host", help="Part ID for the centered seed, default 3031")
    seed.add_argument("--context", type=Path, help="Existing LDraw model for a measured surface target")
    ap.add_argument("--parts", nargs="+", help="Allowed IDs for the added part")
    ap.add_argument("--pose-budget", type=int, default=128, help="Maximum native poses per part in surface search")
    ap.add_argument("--max-additions", type=int, choices=(1, 2), default=1,
                    help="Allow a second part attached to the first and verify both insertions")
    ap.add_argument("--extension-budget", type=int, default=128,
                    help="Maximum second-part poses evaluated per strategy")
    ap.add_argument("--limit", type=int, default=3, help="Maximum distinct parts to export in surface search")
    ap.add_argument("--out", type=Path, default=Path("/tmp/affordance_compile.json"), help="JSON report path")
    ap.add_argument("--ckpt", type=Path, default=CKPT)
    a = ap.parse_args()
    host = a.host or "3031"
    try:
        if a.target:
            from brickgen.affordance_intent import SurfaceTarget, compile_surface

            target = SurfaceTarget(**json.loads(a.target.read_text(encoding="utf-8")))
            report = compile_surface(target, host, a.parts or DEFAULT_PARTS, a.out, context=a.context,
                                     pose_budget=a.pose_budget, limit=a.limit, max_additions=a.max_additions,
                                     extension_budget=a.extension_budget)
            print(f"{report['status']}. {len(report['solutions'])} models. Report at {a.out.resolve()}")
        else:
            if a.context:
                ap.error("--context requires --target")
            if a.max_additions == 2:
                ap.error("--max-additions 2 requires --target")
            compile_intent(a.intent, host, a.out, a.ckpt, a.parts)
    except (OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
