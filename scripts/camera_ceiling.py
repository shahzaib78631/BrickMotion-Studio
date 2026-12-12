"""Camera ceiling on chosen steps: is the camera what the solver gets wrong there?

Replays the teacher-forced run (same SectionCamera wiring as bench.teacher) up to each target step, then on
that step records: the section prior, the camera the solver chose, the true camera (the true completed model
registered to the picture, answer key used for scoring only), the gap between them, and the exact-part count
when the step is re-solved under the true camera held fixed.

cd python && .venv/bin/python ../scripts/camera_ceiling.py 41605:20,23 40271:17 41488:2
Results: <CACHE>/solver/recall/camera-<set>.json
"""
from __future__ import annotations

import concurrent.futures
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import numpy as np  # noqa: E402

from booklet_mpd.solver import bench  # noqa: E402


def _view_dict(v):
    if v is None:
        return None
    return {"yaw": round(float(v.yaw), 2), "pitch": round(float(v.pitch), 2), "roll": round(float(v.roll), 2),
            "scale": round(float(v.scale), 4), "offset": [round(float(x), 1) for x in v.offset]}


def ceiling_set(arg: str) -> dict:
    from booklet_mpd.score import exact_flags
    from booklet_mpd.solver.dataset import cases
    from booklet_mpd.solver.evaluate import canonical
    from booklet_mpd.solver.step import SectionCamera, _angle, solve, solve_start

    set_number, steps = arg.split(":")
    targets = {int(s) for s in steps.split(",")}
    lib, collider = bench._STATE["lib"], bench._STATE["collider"]
    section = SectionCamera()
    cs = list(cases(set_number))
    rows = []

    def exact_of(placed, added):
        pl = canonical(lib, placed, added) if placed else []
        return int(sum(exact_flags(lib, pl, added))) if pl else 0

    for ci, case in enumerate(cs):
        if not targets - {r["step"] for r in rows}:
            break
        base = case.visible if case.visible else case.context
        prev_c = cs[ci - 1] if ci > 0 and cs[ci - 1].file == case.file and cs[ci - 1].step_number == case.step_number - 1 else None
        next_c = cs[ci + 1] if ci + 1 < len(cs) and cs[ci + 1].file == case.file and cs[ci + 1].step_number == case.step_number + 1 else None
        if case.rgb is None:
            continue
        key = case.file
        new = [(p, c) for p, c, _m in case.added]
        chain = dict(prev_rgb=prev_c.rgb if prev_c is not None else None,
                     prev_pts=prev_c.pts_per_px if prev_c is not None else None,
                     next_rgb=next_c.rgb if next_c is not None else None,
                     next_pts=next_c.pts_per_px if next_c is not None else None)
        prior = section.prior(key) if base else None
        alone = False
        if case.visible or not base:
            res = solve(lib, base, new, case.rgb, case.pts_per_px, collider=collider, subbuilds=case.subbuilds,
                        camera=prior, **chain)
        else:
            res, alone = solve_start(lib, base, new, case.rgb, case.pts_per_px, collider=collider,
                                     subbuilds=case.subbuilds)
        if not alone:
            section.add(key, res, len(base))
        if case.step_number not in targets or any(r["step"] == case.step_number for r in rows):
            continue
        t0 = time.time()
        full = list(base) + list(case.added)
        oracle = solve(lib, full, [], case.rgb, case.pts_per_px, collider=collider)
        ores = solve(lib, base, new, case.rgb, case.pts_per_px, collider=collider, subbuilds=case.subbuilds,
                     camera=(oracle.view, oracle.orientation_index, -1e9), **chain)
        row = {"step": case.step_number, "parts": len(case.added), "base": len(base),
               "prior": _view_dict(prior[0]) if prior else None,
               "chosen": _view_dict(res.view), "oracle": _view_dict(oracle.view),
               "angle_chosen_oracle": round(_angle(res.view, oracle.view), 2) if res.view is not None else None,
               "angle_prior_oracle": round(_angle(prior[0], oracle.view), 2) if prior else None,
               "exact_chosen": exact_of(res.placed, case.added),
               "exact_oracle_cam": exact_of(ores.placed, case.added),
               "completed_chosen": round(float(res.completed), 3),
               "completed_oracle_cam": round(float(ores.completed), 3),
               "hypotheses": [round(h, 3) for h in res.hypotheses], "sec": round(time.time() - t0, 1)}
        rows.append(row)
        print(set_number, json.dumps(row), flush=True)
    out = {"set": set_number, "rows": rows}
    (bench.OUT / "recall").mkdir(parents=True, exist_ok=True)
    (bench.OUT / "recall" / f"camera-{set_number}.json").write_text(json.dumps(out, indent=1))
    return out


def main() -> None:
    args = sys.argv[1:]
    with concurrent.futures.ProcessPoolExecutor(len(args), initializer=bench.init_worker) as ex:
        for out in ex.map(ceiling_set, args):
            for r in out["rows"]:
                print(out["set"], r["step"], f"parts {r['parts']}: chosen {r['exact_chosen']} -> true camera "
                      f"{r['exact_oracle_cam']}; angle off {r['angle_chosen_oracle']} deg, prior off "
                      f"{r['angle_prior_oracle']}; scale {r['chosen']['scale'] if r['chosen'] else None} vs "
                      f"{r['oracle']['scale']}")


if __name__ == "__main__":
    main()
