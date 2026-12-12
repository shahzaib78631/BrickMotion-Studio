"""Sub-build steps under the true camera: is the unit built right, and is it attached right?

For each target step: solve with the true camera held fixed (answer key used for scoring only) while recording
what solve_unit built and what place_units offered. Reports:
  unit_internal - best exact count of the unit's parts against the truth after one rigid move (anchored on any
                  same part/colour pair): is the sub-build itself solved right?
  unit_states   - per place_units state, exact count in the main model frame (is the right attach offered?)
  final         - exact count of the step's final placement

cd python && .venv/bin/python ../scripts/unit_attach_check.py 41605:20,23 40271:17
"""
from __future__ import annotations

import concurrent.futures
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import numpy as np  # noqa: E402

from booklet_mpd.solver import bench  # noqa: E402
import os  # noqa: E402
DETAIL = os.environ.get("DETAIL") == "1"


def _best_rigid(lib, pred, truth):
    """Max exact count of pred vs truth after moving pred by one rigid transform (anchor pairs)."""
    from booklet_mpd.score import exact_flags
    best, best_detail = 0, None
    for p, c, m in pred:
        for q, d, t in truth:
            if p != q or c != d:
                continue
            T = np.asarray(t, float) @ np.linalg.inv(np.asarray(m, float))
            moved = [(a, b, T @ np.asarray(x, float)) for a, b, x in pred]
            fl = exact_flags(lib, moved, truth)
            if best_detail is None or sum(fl) > best:
                best = int(sum(fl))
                Ti = np.linalg.inv(T)
                best_detail = {"pred_ok": [f"{a}@{np.round(x[:3, 3], 1).tolist()}" + ("" if f else " X") for (a, b, x), f in zip(moved, fl)],
                               "truth": [f"{a}@{np.round(np.asarray(x)[:3, 3], 1).tolist()}" for a, b, x in truth]}
    if DETAIL:
        print("DETAIL", json.dumps(best_detail))
    return best


def check(arg: str) -> dict:
    from booklet_mpd.score import exact_flags
    from booklet_mpd.solver import step as S
    from booklet_mpd.solver import subbuild as SB
    from booklet_mpd.solver.dataset import cases
    from booklet_mpd.solver.evaluate import canonical

    set_number, steps = arg.split(":")
    targets = {int(s) for s in steps.split(",")}
    lib, collider = bench._STATE["lib"], bench._STATE["collider"]
    cs = list(cases(set_number))
    rows = []
    captured = {"units": [], "ustates": []}
    orig_su, orig_pu = SB.solve_unit, SB.place_units

    current = {}

    def su(*a, **k):
        if os.environ.get("TRUE_UNIT") == "1" and current.get("truth"):
            view = a[2]
            o_up = np.asarray(view.orientation, float)
            facing = np.eye(4)
            facing[:3, :3] = o_up
            out = {"parts": [(p, c, np.asarray(m, float)) for p, c, m in current["truth"]], "facing": facing}
            captured["units"].append(out)
            return out
        if "time_budget" in k:
            k["time_budget"] *= float(os.environ.get("UNIT_BUDGET_X", "1"))
        out = orig_su(*a, **k)
        captured["units"].append(out)
        return out

    def pu(*a, **k):
        out = orig_pu(*a, **k)
        captured["ustates"].append(out)
        return out

    S.solve_unit, S.place_units = su, pu
    for i, case in enumerate(cs):
        if case.step_number not in targets or case.rgb is None or not case.visible:
            continue
        prev_c = cs[i - 1] if i > 0 and cs[i - 1].file == case.file and cs[i - 1].step_number == case.step_number - 1 else None
        next_c = cs[i + 1] if i + 1 < len(cs) and cs[i + 1].file == case.file and cs[i + 1].step_number == case.step_number + 1 else None
        base = list(case.visible)
        oracle = S.solve(lib, base + list(case.added), [], case.rgb, case.pts_per_px, collider=collider)
        current["truth"] = list(case.added)
        captured["units"].clear()
        captured["ustates"].clear()
        res = S.solve(lib, base, [(p, c) for p, c, _m in case.added], case.rgb, case.pts_per_px, collider=collider,
                      subbuilds=case.subbuilds, camera=(oracle.view, oracle.orientation_index, -1e9),
                      prev_rgb=prev_c.rgb if prev_c else None, prev_pts=prev_c.pts_per_px if prev_c else None,
                      next_rgb=next_c.rgb if next_c else None, next_pts=next_c.pts_per_px if next_c else None)
        truth = list(case.added)
        specs, left = S._units(lib, [(p, c) for p, c, _m in truth], case.subbuilds)
        units = []
        for u in captured["units"]:
            if u is None:
                units.append(None)
                continue
            alts = [u] + list(u.get("alternatives") or [])
            units.append({"n_parts": len(u["parts"]), "parts": [p for p, _c, _m in u["parts"]],
                          "internal": [_best_rigid(lib, a["parts"], truth) for a in alts]})
        ust = []
        for states in captured["ustates"]:
            ex = []
            for st in states[:12]:
                pl = canonical(lib, st.placed, truth) if st.placed else []
                ex.append(int(sum(exact_flags(lib, pl, truth))) if pl else 0)
            ust.append(ex)
        fin = canonical(lib, res.placed, truth) if res.placed else []
        row = {"step": case.step_number, "parts": len(truth), "spec_parts": [len(s["per_copy"]) for s in specs],
               "left_to_main": len(left), "units": units, "unit_states": ust,
               "final": int(sum(exact_flags(lib, fin, truth))) if fin else 0, "status": res.status}
        rows.append(row)
        print(set_number, json.dumps(row), flush=True)
    return {"set": set_number, "rows": rows}


def main() -> None:
    with concurrent.futures.ProcessPoolExecutor(len(sys.argv[1:]), initializer=bench.init_worker) as ex:
        for out in ex.map(check, sys.argv[1:]):
            pass


if __name__ == "__main__":
    main()
