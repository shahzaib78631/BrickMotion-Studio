"""Per part: on the steps the solver gets wrong, is each true new-part seat generated, and where does it rank?

Teacher-forced, answer key for scoring only. Reads the step list from layout_recall.py's results (steps whose true
layout was not ranked first). For every true new part of those steps:
  gen_base   - its true pose is among candidates(part, true model before the step)
  gen_parent - ... or among candidates(part, that model + the step's other true new parts) (a part seated on a
               new part of the same step only gets candidates once its parent is placed)
  rank       - rank of the true pose in the solver's own per-part pre-score (score_candidates_calibrated, under
               the camera the solver registered, nothing else drawn), among non-colliding candidates
  solved     - the solver's final placement of this part was exact
  view_ok    - the solver's step placement got at least one part exact (a rough camera sanity flag)

cd python && .venv/bin/python ../scripts/part_recall.py --workers 2
Results: <CACHE>/solver/recall/parts-<set>.json
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

from booklet_mpd.solver import bench  # noqa: E402

PER_PART = 12   # solve_step_exact keeps this many candidates per part


def _same_pose(lib, p, c, m, truth_entry) -> bool:
    from booklet_mpd.score import exact_flags
    return bool(exact_flags(lib, [(p, c, np.asarray(m, float))], [truth_entry])[0])


def analyse_set(set_number: str) -> dict:
    import layout_recall as LR
    from booklet_mpd.solver.candidates import candidates
    from booklet_mpd.solver.dataset import cases as all_cases
    from booklet_mpd.solver.exact_place import score_candidates_calibrated
    from booklet_mpd.solver.picture import Picture
    from booklet_mpd.viewfit import BOOKLET_SCALE
    from booklet_mpd.solver.place import DELTAS, distinct
    from booklet_mpd.solver.scorer import ModelScorer
    from booklet_mpd.solver.step import MIN_ARROW_PIXELS
    from booklet_mpd.score import exact_flags
    from booklet_mpd.solver.evaluate import canonical

    lib, collider = bench._STATE["lib"], bench._STATE["collider"]
    recall = json.loads((bench.OUT / "recall" / f"{set_number}.json").read_text())
    wrong = {r["step"] for r in recall["rows"] if "skip" not in r and "error" not in r and r.get("rank") != 0}
    cs = list(all_cases(set_number))
    rows = []
    for i, case in enumerate(cs):
        if case.step_number not in wrong or case.rgb is None or not case.visible:
            continue
        base = list(case.visible)
        prev_c, next_c = LR._chain(cs, i)
        try:
            res = LR._solve(case, base, prev_c, next_c)
            solved_flags = exact_flags(lib, canonical(lib, res.placed, case.added), case.added) if res.placed else []
            picture = Picture.from_rgb(case.rgb, case.pts_per_px, BOOKLET_SCALE / case.pts_per_px)
            codes = sorted({c for _p, c, _m in base} | {c for _p, c, _m in case.added})
            scorer = ModelScorer(lib, base, picture, res.view, codes)
            deltas = DELTAS if int(picture.arrows.sum()) >= MIN_ARROW_PIXELS else (0.0,)
            # which true parts the solver got right (exact_flags marks predicted parts; map back by pose)
            solved_truth = set()
            for (p, c, m), f in zip(canonical(lib, res.placed, case.added), solved_flags):
                if f:
                    for k, t in enumerate(case.added):
                        if k not in solved_truth and _same_pose(lib, p, c, m, t):
                            solved_truth.add(k)
                            break
            parts = []
            for k, (p, c, m) in enumerate(case.added):
                others = [t for j, t in enumerate(case.added) if j != k]
                cb = distinct(lib, p, candidates(lib, p, base))
                gen_base = any(_same_pose(lib, p, c, x["matrix"], (p, c, m)) for x in cb)
                cp = distinct(lib, p, candidates(lib, p, base + others)) if others else cb
                gen_parent = gen_base or any(_same_pose(lib, p, c, x["matrix"], (p, c, m)) for x in cp)
                pool = cb if gen_base else cp
                collider.set_model(base)
                pool = [x for x in pool if not collider.hits(p, np.asarray(x["matrix"], float))]
                rank = None
                if pool:
                    scored = score_candidates_calibrated(lib, scorer, [], p, c, pool, deltas=deltas)
                    order = sorted(range(len(scored)), key=lambda q: -float(scored[q].score))
                    for r_, q in enumerate(order):
                        if _same_pose(lib, p, c, pool[q]["matrix"], (p, c, m)):
                            rank = r_
                            break
                parts.append({"part": p, "colour": c, "gen_base": gen_base, "gen_parent": gen_parent,
                              "n_cands": len(pool), "rank": rank, "solved": k in solved_truth})
            rows.append({"step": case.step_number, "n_new": len(case.added), "view_ok": bool(solved_truth),
                         "parts": parts})
        except Exception as error:  # noqa: BLE001
            rows.append({"step": case.step_number, "error": f"{type(error).__name__}: {error}"[:200]})
        print(set_number, rows[-1].get("step"), "done", flush=True)
    out = {"set": set_number, "rows": rows}
    (bench.OUT / "recall" / f"parts-{set_number}.json").write_text(json.dumps(out, indent=1))
    return out


def report(results: list[dict]) -> None:
    parts = [(r, p) for res in results for r in res["rows"] if "parts" in r for p in r["parts"]]
    wrong = [(r, p) for r, p in parts if not p["solved"]]
    print(f"steps analysed: {sum(1 for res in results for r in res['rows'] if 'parts' in r)}; "
          f"new parts: {len(parts)}; solved exactly: {len(parts) - len(wrong)}; wrong: {len(wrong)}")
    if not wrong:
        return
    n = len(wrong)
    no_gen = sum(1 for _r, p in wrong if not p["gen_parent"])
    parent_only = sum(1 for _r, p in wrong if p["gen_parent"] and not p["gen_base"])
    ranked = [p["rank"] for _r, p in wrong if p["rank"] is not None]
    print(f"of the {n} wrong parts:")
    print(f"  true seat never generated:            {no_gen} ({no_gen / n:.0%})")
    print(f"  generated only once a same-step parent is in: {parent_only} ({parent_only / n:.0%})")
    for k in (1, 3, PER_PART, 30):
        hit = sum(1 for x in ranked if x < k)
        print(f"  true seat in the part's own top-{k:<3d}:      {hit} ({hit / n:.0%})")
    bad_view = sum(1 for r, p in wrong if not r["view_ok"])
    print(f"  in steps with no part exact (camera likely off): {bad_view} ({bad_view / n:.0%})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", default=["40353", "41605", "40271", "41488"])
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    with concurrent.futures.ProcessPoolExecutor(a.workers, initializer=bench.init_worker) as ex:
        results = list(ex.map(analyse_set, a.sets))
    report(results)


if __name__ == "__main__":
    main()
