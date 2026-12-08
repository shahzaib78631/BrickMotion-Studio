"""Run the two-part surface benchmark using identical pose caps for both strategies."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .affordance_intent import SurfaceTarget, _write_text, compile_surface
from .native import ROOT


FIXTURES = ROOT / "samples" / "affordance"
DEFAULT_CASES = FIXTURES / "two-part-cases.json"


def run_case(case: dict, case_dir: Path, out: Path, pose_budget: int, extension_budget: int) -> dict:
    return compile_surface(
        SurfaceTarget(**case["target"]), case.get("host", "3031"), case["parts"], out,
        context=case_dir / case["context"] if "context" in case else None,
        pose_budget=pose_budget, max_additions=2, extension_budget=extension_budget,
    )


def meets_expectation(case: dict, report: dict) -> bool:
    first = report["search"]["first_moves"]
    if first["static_hits"] or first["parts_at_pose_budget"] or report["search"]["skipped_parts"]:
        return False
    if "expected_additions" in case:
        return any(
            [addition["part"] for addition in solution["additions"]] == case["expected_additions"]
            for solution in report["solutions"]
        )

    fixed = report["context"]
    return not report["solutions"] and any(
        row["failed_step"] == case["blocked_step"]
        and (blocker := row["insertion"].get("blocker")) is not None
        and blocker < len(fixed) and fixed[blocker]["part"] == case["blocking_part"]
        for row in report["insertion_rejections"]
    )


def run(cases: Path, out_dir: Path, pose_budget: int, extension_budget: int) -> dict:
    entries = json.loads(cases.read_text(encoding="utf-8"))
    results = []
    for case in entries:
        path = out_dir / case["name"] / "report.json"
        report = run_case(case, cases.parent, path, pose_budget, extension_budget)
        baseline = report["connector_baseline"]
        results.append({
            "name": case["name"], "split": case["split"], "passed": meets_expectation(case, report),
            "one_part_static_hits": report["search"]["first_moves"]["static_hits"],
            "surface": report["search"]["extensions"], "connector_only": baseline and baseline["search"],
            "report": str(path.relative_to(out_dir)),
        })
    summary = {"pose_budget_per_part": pose_budget, "extension_budget_per_strategy": extension_budget,
               "cases": results, "passed": bool(results) and all(case["passed"] for case in results)}
    path = out_dir / "benchmark.json"
    _write_text(path, json.dumps(summary, indent=2) + "\n")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pose-budget", type=int, default=512)
    parser.add_argument("--extension-budget", type=int, default=512)
    args = parser.parse_args()
    report = run(args.cases, args.out, args.pose_budget, args.extension_budget)
    for case in report["cases"]:
        measured, baseline = case["surface"] or {}, case["connector_only"] or {}
        print(f"{case['name']}: {'pass' if case['passed'] else 'fail'}"
              f" | first verified pose: surface {measured.get('first_verified_pose')}"
              f", connector {baseline.get('first_verified_pose')}")
    print(args.out / "benchmark.json")
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
