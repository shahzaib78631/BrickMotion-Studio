"""Benchmark runners (answer key for scoring only): teacher-forced booklet steps, parts reading,
free-run booklets and the MEPNet datasets. Results are cached per set under
.cache/booklet-mpd/solver/<mode>/<set>.json so reports can be rebuilt without recomputation."""
from __future__ import annotations

import json
import os
import time
import traceback
from pathlib import Path

import numpy as np

from .dataset import CACHE

# BOOKLET_SOLVER_TAG keeps an A/B variant's cached results apart from the default run
OUT = CACHE / "solver" / os.environ["BOOKLET_SOLVER_TAG"] if os.environ.get("BOOKLET_SOLVER_TAG") else CACHE / "solver"
_STATE: dict = {}


def init_worker(oracle: bool = True):
    from assembly_model.ldraw import load_library

    from .collide import Collider
    _STATE["lib"] = load_library(str(Path(__file__).resolve().parents[3] / "public/ldraw"))
    _STATE["collider"] = Collider(_STATE["lib"], use_oracle=oracle)


def part_features(sc, result) -> dict:
    if sc is None:
        return {}
    return {"completed": float(result.completed),
            "score": float(sc.score), "colour": float(sc.colour), "edge": float(sc.edge), "delta": float(sc.delta),
            "margin": float(sc.margin), "changed": int(sc.changed), "seated": float(sc.seated),
            "registration": float(result.registration), "fit_iou": float(result.fit_iou)}


def teacher_set(set_number: str, force: bool = False) -> dict:
    """Teacher-forced: true model before each step and true new-part identities are given."""
    from .dataset import cases
    from .evaluate import step_scores
    from .step import solve

    path = OUT / "teacher" / f"{set_number}.json"
    if path.exists() and not force:
        return json.loads(path.read_text())
    lib, collider = _STATE["lib"], _STATE["collider"]
    rows = []
    t0 = time.time()
    from .step import SectionCamera, solve_start
    section = SectionCamera()
    all_cases = list(cases(set_number))
    for ci, case in enumerate(all_cases):
        base = case.visible if case.visible else case.context
        prev_c = all_cases[ci - 1] if ci > 0 and all_cases[ci - 1].file == case.file and all_cases[ci - 1].step_number == case.step_number - 1 else None
        next_c = all_cases[ci + 1] if ci + 1 < len(all_cases) and all_cases[ci + 1].file == case.file and all_cases[ci + 1].step_number == case.step_number + 1 else None
        frame_free = not base
        row = {"step": case.step_number, "index": case.booklet_step, "parts": len(case.added), "base": len(base),
               "frame_free": frame_free}
        if case.rgb is None:
            row.update(status="no picture", exact=0, all_exact=False, features=[])
            rows.append(row)
            continue
        try:
            key = getattr(case, "file", None)
            new = [(p, c) for p, c, _m in case.added]
            alone = False
            if case.visible or not base:
                result = solve(lib, base, new, case.rgb, case.pts_per_px, collider=collider,
                               subbuilds=case.subbuilds, camera=section.prior(key) if base else None,
                               prev_rgb=prev_c.rgb if prev_c is not None else None,
                               prev_pts=prev_c.pts_per_px if prev_c is not None else None,
                               next_rgb=next_c.rgb if next_c is not None else None,
                               next_pts=next_c.pts_per_px if next_c is not None else None)
            else:      # a sub-model starts: drawn on the model so far, or alone (scored up to a rigid move)
                result, alone = solve_start(lib, base, new, case.rgb, case.pts_per_px, collider=collider,
                                            subbuilds=case.subbuilds)
            row["alone"] = alone
            if not alone:
                section.add(key, result, len(base))
            scores = step_scores(lib, result.placed, case.added, frame_free=frame_free or alone)
            from ..score import exact_flags
            from .evaluate import canonical, aligned
            placed = aligned(lib, result.placed, case.added)[0] if frame_free or alone else canonical(lib, result.placed, case.added)
            flags = exact_flags(lib, placed, case.added) if placed else []
            row.update(status=result.status, **scores,
                       features=[{**part_features(sc, result), "part": p, "exact": bool(f)} for (p, _c, _m), sc, f in zip(result.placed, result.scores, flags)])
        except Exception as error:
            row.update(status=f"error: {type(error).__name__}: {error}"[:200], exact=0, all_exact=False, features=[],
                       trace=traceback.format_exc()[-800:])
        rows.append(row)
    out = {"set": set_number, "rows": rows, "seconds": time.time() - t0}
    out["summary"] = summarise([out])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1))
    return out


def summarise(results: list[dict]) -> dict:
    parts = sum(r["parts"] for res in results for r in res["rows"] if not r["frame_free"])
    exact = sum(r.get("exact", 0) for res in results for r in res["rows"] if not r["frame_free"])
    steps = [r for res in results for r in res["rows"] if not r["frame_free"]]
    return {"sets": len(results), "steps": len(steps), "parts": parts, "exact": exact,
            "part_accuracy": exact / parts if parts else None,
            "step_accuracy": (sum(r.get("all_exact", False) for r in steps) / len(steps)) if steps else None}


def family(set_number: str) -> str:
    """Technic sets are the 42xxx line; everything else here is studded (System / BrickHeadz)."""
    return "technic" if str(set_number).startswith("42") else "studded"


def parts_set(set_number: str, force: bool = False) -> dict:
    """Parts reading against the answer key: per step, does the read (part, colour) multiset match?"""
    from ..inventory_check import _plain, base_number
    from .dataset import cases, extract_of
    from .evaluate import same_colour, same_part
    from .parts import element_index, read_parts

    path = OUT / "parts" / f"{set_number}.json"
    if path.exists() and not force:
        return json.loads(path.read_text())
    lib = _STATE["lib"]
    t0 = time.time()
    extract, folder = extract_of(set_number)
    import pymupdf

    from .dataset import pairs
    from .parts import rebrickable_client
    from .pipeline import inventory_fallback
    index = element_index()
    client = rebrickable_client()
    doc = pymupdf.open(str(pairs()[set_number].pdf))
    steps, report = read_parts(lib, extract, folder, index, client,
                               fallback=inventory_fallback(lib, doc, extract, index, client), doc=doc)
    rows = []
    for case in cases(set_number, with_images=False):
        read = steps[case.booklet_step] if case.booklet_step < len(steps) else None
        pred = list(read.parts) if read else []
        truth = [(p, c) for p, c, _m in case.added]
        used, hit = [False] * len(pred), 0
        for tp, tc in truth:
            for i, (pp, pc) in enumerate(pred):
                if not used[i] and same_colour(pc, tc) and same_part(lib, pp, tp):
                    used[i] = True
                    hit += 1
                    break
        rows.append({"step": case.step_number, "truth": len(truth), "predicted": len(pred), "hit": hit,
                     "ok": hit == len(truth) == len(pred), "confidence": float(min(read.confidence, default=0.0)) if read else 0.0})
    out = {"set": set_number, "rows": rows, "report": report, "seconds": time.time() - t0}
    out["summary"] = summarise_parts([out])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, default=str))
    return out


def summarise_parts(results: list[dict]) -> dict:
    rows = [r for res in results for r in res["rows"]]
    truth, pred, hit = (sum(r[k] for r in rows) for k in ("truth", "predicted", "hit"))
    return {"sets": len(results), "steps": len(rows), "recall": hit / truth if truth else None,
            "precision": hit / pred if pred else None,
            "step_accuracy": sum(r["ok"] for r in rows) / len(rows) if rows else None}


def aggregate(mode: str, results: list[dict]) -> dict:
    by = {"all": results}
    for fam in ("studded", "technic"):
        by[fam] = [r for r in results if family(r["set"]) == fam]
    fn = {"teacher": summarise, "parts": summarise_parts, "freerun": summarise_freerun}[mode]
    return {k: fn(v) for k, v in by.items() if v}


def summarise_freerun(results: list[dict]) -> dict:
    ok = [r for r in results if "model" in r]
    if not ok:
        return {"sets": len(results)}
    parts = sum(r["model"]["parts"] for r in ok)
    exact = sum(r["model"]["exact"] for r in ok)
    return {"sets": len(results), "parts": parts, "exact": exact,
            "component_accuracy": exact / parts if parts else None,
            "model_accuracy": float(np.mean([r["model"]["model_accuracy"] for r in ok])),
            "mean_chamfer": float(np.mean([r["model"]["chamfer"] for r in ok if np.isfinite(r["model"]["chamfer"])] or [np.nan])),
            "step_accuracy_free": float(np.mean([r.get("step_accuracy", 0.0) for r in ok]))}


def mepnet_sets(dataset: str) -> list[str]:
    from .mepnet import sets
    return [f"{dataset}/{s}" for s in sets(dataset)]


def mepnet_teacher(item: str, force: bool = False) -> dict:
    """MEPNet component-wise / stepwise protocol: true model before each op and the new parts given."""
    from ..score import exact_flags
    from ..viewfit import BOOKLET_SCALE
    from . import mepnet
    from .evaluate import canonical
    from .register import rank_views
    from .step import solve

    dataset, name = item.split("/")
    path = OUT / "mepnet_teacher" / dataset / f"{name}.json"
    if path.exists() and not force:
        return json.loads(path.read_text())
    lib, collider = _STATE["lib"], _STATE["collider"]
    ops = mepnet.operations(dataset, name)
    t0 = time.time()
    rows = []
    px_per_ldu = mepnet.pixel_scale(lib, ops[0].parts, mepnet.load_rgb(ops[0].image)) if ops and ops[0].parts else None
    pts = BOOKLET_SCALE / px_per_ldu if px_per_ldu else None
    base = list(ops[0].parts) if ops else []
    for op in ops[1:]:
        singles = [p for p in op.parts] if not op.submodules else []
        row = {"step": op.index, "components": len(op.parts) + op.submodules if not op.submodules else None,
               "submodules": op.submodules, "frame_free": False}
        if op.submodules:
            # submodule ops are not attempted: each submodel reference and each loose part is a miss
            files = mepnet.parse_mpd((mepnet.DATA / f"{dataset}_lpub3d" / name / "model.ldr").read_text())
            root = next(iter(files))
            loose = sum(1 for r, _c, _m in files[root][op.index] if r not in files)
            row.update(parts=loose + op.submodules, exact=0, all_exact=False, status="submodule op", features=[])
        else:
            row["parts"] = len(singles)
            try:
                # MEPNet's camera is fixed within a set: read its orientation off the previous render,
                # which shows exactly the given model so far
                prev = rank_views(lib, base, mepnet.load_rgb(ops[op.index - 1].image), None, None, top=1)
                result = solve(lib, base, [(p, c) for p, c, _m in singles], mepnet.load_rgb(op.image), pts, collider=collider,
                               orientations=[prev[0][1]] if prev else None)
                placed = canonical(lib, result.placed, singles)
                flags = exact_flags(lib, placed, singles) if placed else []
                row.update(status=result.status, exact=int(sum(flags)), all_exact=bool(len(flags) == len(singles) and all(flags)),
                           features=[{**part_features(sc, result), "part": p, "exact": bool(f)} for (p, _c, _m), sc, f in zip(result.placed, result.scores, flags)])
            except Exception as error:
                row.update(status=f"error: {type(error).__name__}: {error}"[:200], exact=0, all_exact=False, features=[],
                           trace=traceback.format_exc()[-800:])
        rows.append(row)
        base = base + list(op.parts)
    out = {"set": item, "rows": rows, "px_per_ldu": px_per_ldu, "seconds": time.time() - t0}
    out["summary"] = summarise([out])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1))
    return out


def mepnet_summary(results: list[dict]) -> dict:
    return summarise(results)


def truth_model(set_number: str) -> list:
    """The answer key's whole model, every submodel expanded into the main model's frame."""
    from .dataset import pairs
    from .mepnet import flatten, parse_mpd
    from .dataset import audit_rows
    files = parse_mpd(Path(audit_rows()[set_number].get("omr_file") or pairs()[set_number].omr).read_text(errors="replace"))
    return flatten(files, next(iter(files)), np.eye(4))


def freerun_set(set_number: str, force: bool = False) -> dict:
    """Free-run from the PDF (extract, parts reading, step-by-step placement); answer key only scores."""
    from . import pipeline
    from .confidence import threshold
    from .dataset import extract_of, pairs
    from .evaluate import model_scores
    from .parts import element_index

    path = OUT / "freerun" / f"{set_number}.json"
    if path.exists() and not force:
        return json.loads(path.read_text())
    lib, collider = _STATE["lib"], _STATE["collider"]
    t0 = time.time()
    data, folder = extract_of(set_number)
    from .parts import rebrickable_client
    run = pipeline.run(lib, Path(pairs()[set_number].pdf), data, folder, element_index(), collider=collider,
                       client=rebrickable_client())
    (OUT / "freerun").mkdir(parents=True, exist_ok=True)
    written = pipeline.write(run, OUT / "freerun" / f"{set_number}.mpd", set_number, threshold())
    truth = [(p, c, m) for p, c, m in truth_model(set_number)]
    model = run.model
    scores = model_scores(lib, model, truth)
    flags = scores.pop("flags")
    k, steps_ok, conf_rows = 0, [], []
    for group, confs in zip(run.groups, run.confidences):
        f = flags[k:k + len(group)]
        k += len(group)
        if group:
            steps_ok.append(all(f))
        conf_rows += [(float(c), bool(e)) for c, e in zip(confs, f)]
    from .confidence import model_hash
    out = {"set": set_number, "model": scores, "written": written, "incomplete_from": run.failed_from,
           "unsupported_from": run.unsupported_from, "review": run.review, "confidence_model": model_hash(),
           "step_accuracy": float(np.mean(steps_ok)) if steps_ok else 0.0, "confidence": conf_rows,
           "parts_reading": run.parts_report, "rows": run.rows, "seconds": time.time() - t0}
    out["summary"] = {k2: scores[k2] for k2 in ("parts", "predicted", "exact", "component_accuracy")}
    path.write_text(json.dumps(out, indent=1, default=str))
    return out


MEPNET_PUBLISHED = {   # MEPNet (Wang et al., ECCV 2022) Table 1: component pose acc / stepwise acc (%), teacher-forced
    "synthetic_test": (96.96, 93.41), "classics": (88.69, 90.29), "architecture": (83.47, 82.23)}


def _load(mode: str) -> dict[str, dict]:
    out = {}
    for path in sorted((OUT / mode).rglob("*.json")):
        if path.name.startswith("._"):
            continue
        r = json.loads(path.read_text())
        if not isinstance(r, dict) or "set" not in r:
            continue
        out[r["set"]] = r
    return out


def report_text() -> str:
    from ..protocol import heldout_sets, tuning_sets
    from .dataset import grades
    g = grades()
    grade = {r["set"]: r["grade"] for r in g}
    splits = {"train": set(tuning_sets(g)), "validation": set(heldout_sets(g, "validation")), "test": set(heldout_sets(g, "test"))}
    lines = []
    for mode, fn in (("teacher", summarise), ("parts", summarise_parts), ("freerun", summarise_freerun)):
        results = _load(mode)
        if not results:
            continue
        lines.append(f"== {mode}")
        for split, members in splits.items():
            for gr in ("A", "B"):
                for fam in ("studded", "technic"):
                    sel = [r for s, r in results.items() if s in members and grade.get(s) == gr and family(s) == fam]
                    if sel:
                        lines.append(f"  {split:10s} grade {gr} {fam:8s} {json.dumps(fn(sel))}")
    for mode in ("mepnet_teacher",):
        for ds, (comp, stepwise) in MEPNET_PUBLISHED.items():
            sel = [json.loads(p.read_text()) for p in sorted((OUT / mode / ds).glob("*.json"))]
            if sel:
                s = summarise(sel)
                lines.append(f"== {mode} {ds}: ours component {100 * (s['part_accuracy'] or 0):.1f}% stepwise "
                             f"{100 * (s['step_accuracy'] or 0):.1f}% over {s['steps']} ops / {s['parts']} components "
                             f"(step 0 excluded) | MEPNet published {comp} / {stepwise}")
    return "\n".join(lines)


def fit_confidence(target: float = 0.9, write: bool = True) -> dict:
    """Fit the confidence combiner on TRAIN teacher-forced placements only and pick the flag threshold
    (lowest confidence whose unflagged parts are exact at `target`)."""
    from ..confidence import choose_threshold
    from ..protocol import assert_tuning_allowed, tuning_sets
    from . import confidence
    from .dataset import grades
    from .step import StepResult
    train = set(tuning_sets(grades()))
    rows = []
    for s, r in _load("teacher").items():
        if s not in train:
            continue
        assert_tuning_allowed(s, grades())
        for row in r["rows"]:
            if row["frame_free"]:
                continue
            for f in row["features"]:
                if "registration" not in f:
                    continue
                rows.append(({k: f.get(k, 0.0) for k in confidence.FEATURES}, bool(f["exact"])))
    model = confidence.fit(rows)
    scored = [(confidence.predict(c, model), e) for c, e in rows]
    model["threshold"] = choose_threshold(scored, target)
    model["fit_on"] = {"sets": sorted(s for s in _load("teacher") if s in train), "parts": len(rows), "target": target}
    model["calibration_train"] = confidence.calibration(scored)
    if write:
        confidence.MODEL_PATH.write_text(json.dumps(model, indent=1))
    return model
