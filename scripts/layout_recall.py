"""Does the true layout survive in the solver's hypotheses, and do later pictures pick it?

Teacher-forced (true model before each step, true new-part identities), answer key used for scoring only.
For every step: the rank of the first all-exact layout among the solver's top layouts (best + alternatives).
For steps where the truth is ranked but not first: re-solve the NEXT step(s) on top of each candidate layout and
record which candidate's continuation explains the later pictures best (summed `completed`), i.e. whether
booklet-wide reasoning would recover it.

cd python && .venv/bin/python ../scripts/layout_recall.py --sets 41488 40271 --workers 2 [--look 2 --top 6]
Results: <CACHE>/solver/recall/<set>.json (CACHE is on the external drive).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import numpy as np  # noqa: E402

from booklet_mpd.solver import bench  # noqa: E402


def _all_exact(lib, placed, truth) -> bool:
    from booklet_mpd.score import exact_flags
    from booklet_mpd.solver.evaluate import canonical
    if len(placed) != len(truth):
        return False
    moved = canonical(lib, placed, truth)
    return bool(moved) and all(exact_flags(lib, moved, truth))


def _solve(case, base, prev_c, next_c, camera=None):
    from booklet_mpd.solver.step import solve
    lib, collider = bench._STATE["lib"], bench._STATE["collider"]
    return solve(lib, base, [(p, c) for p, c, _m in case.added], case.rgb, case.pts_per_px, collider=collider,
                 subbuilds=case.subbuilds, camera=camera,
                 prev_rgb=prev_c.rgb if prev_c is not None else None,
                 prev_pts=prev_c.pts_per_px if prev_c is not None else None,
                 next_rgb=next_c.rgb if next_c is not None else None,
                 next_pts=next_c.pts_per_px if next_c is not None else None)


def _chain(cases, i):
    """Index i's previous / next case when they are consecutive steps of the same file."""
    c = cases[i]
    prev_c = cases[i - 1] if i > 0 and cases[i - 1].file == c.file and cases[i - 1].step_number == c.step_number - 1 else None
    next_c = cases[i + 1] if i + 1 < len(cases) and cases[i + 1].file == c.file and cases[i + 1].step_number == c.step_number + 1 else None
    return prev_c, next_c


def _same_entry(a, b) -> bool:
    return a[0] == b[0] and a[1] == b[1] and np.allclose(np.asarray(a[2], float), np.asarray(b[2], float), atol=0.01)


def recall_set(set_number: str, top: int, look: int) -> dict:
    from booklet_mpd.solver.dataset import cases as all_cases
    from booklet_mpd.solver.step import SectionCamera
    lib = bench._STATE["lib"]
    cs = list(all_cases(set_number))
    section = SectionCamera()
    rows = []
    t0 = time.time()
    for i, case in enumerate(cs):
        base = case.visible if case.visible else case.context
        row = {"step": case.step_number, "parts": len(case.added), "base": len(base)}
        if case.rgb is None or not base or not case.visible:
            row["skip"] = "no picture" if case.rgb is None else "frame-free or sub-model start"
            rows.append(row)
            continue
        prev_c, next_c = _chain(cs, i)
        try:
            res = _solve(case, base, prev_c, next_c, camera=section.prior(case.file))
            section.add(case.file, res, len(base))
            layouts = [res.placed] + [st.placed for st in res.alternatives]
            ranks = [k for k, lay in enumerate(layouts[:max(top, 10)]) if _all_exact(lib, lay, case.added)]
            row.update(n_layouts=len(layouts), rank=ranks[0] if ranks else None)
            # lookahead: only when the truth is in the top `top` but not first, and later steps chain on this one
            if row["rank"] is not None and 0 < row["rank"] < top and next_c is not None:
                look_rows = []
                for k, lay in enumerate(layouts[:top]):
                    total, cur_base, j = 0.0, list(base) + list(lay), i
                    for _h in range(look):
                        _p, nxt = _chain(cs, j)
                        if nxt is None or nxt.rgb is None:
                            break
                        # the next step's model = this step's model with the true new parts swapped for `lay`
                        if not all(any(_same_entry(t, v) for v in nxt.visible) for t in cs[j].added):
                            break
                        _p2, nxt2 = _chain(cs, j + 1)
                        r2 = _solve(nxt, cur_base, cs[j], nxt2)
                        total += float(r2.completed)
                        cur_base = cur_base + list(r2.placed)
                        j += 1
                    look_rows.append({"k": k, "truth": k in ranks, "look": total, "horizon": j - i})
                row["look"] = look_rows
                best = max(look_rows, key=lambda r: r["look"]) if look_rows else None
                row["look_picks_truth"] = bool(best and best["truth"] and best["horizon"] > 0)
        except Exception as error:  # noqa: BLE001
            row["error"] = f"{type(error).__name__}: {error}"[:200]
        rows.append(row)
        print(set_number, row.get("step"), "rank", row.get("rank"), "look", row.get("look_picks_truth"), flush=True)
    out = {"set": set_number, "rows": rows, "seconds": time.time() - t0, "top": top, "look": look}
    path = bench.OUT / "recall" / f"{set_number}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1))
    return out


def report(results: list[dict]) -> None:
    rows = [r for res in results for r in res["rows"] if "skip" not in r and "error" not in r]
    n = len(rows)
    if not n:
        print("no scored steps")
        return
    for k in (1, 3, 6, 10):
        hit = sum(1 for r in rows if r.get("rank") is not None and r["rank"] < k)
        print(f"top-{k:<2d} layout recall: {hit}/{n} = {hit / n:.1%}")
    amb = [r for r in rows if "look" in r]
    usable = [r for r in amb if any(x["horizon"] > 0 for x in r["look"])]
    picked = sum(1 for r in usable if r["look_picks_truth"])
    print(f"truth ranked 2..top: {len(amb)} steps; later pictures pick the truth in {picked}/{len(usable)}")
    errs = sum(1 for res in results for r in res["rows"] if "error" in r)
    if errs:
        print(f"errors: {errs}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", nargs="+", required=True)
    ap.add_argument("--top", type=int, default=6)
    ap.add_argument("--look", type=int, default=2)
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    with concurrent.futures.ProcessPoolExecutor(a.workers, initializer=bench.init_worker) as ex:
        results = list(ex.map(recall_set, a.sets, [a.top] * len(a.sets), [a.look] * len(a.sets)))
    report(results)


if __name__ == "__main__":
    main()
