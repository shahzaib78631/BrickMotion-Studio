"""10-MOC falsification benchmark for the .vprog parametric construction language.

Compiles 10 diverse .vprog vehicle programs through strict native `bm` and
standalone `bm plan` certification, computes honest idiom- and option-level
reuse ratios, scores multi-view silhouette/depth/normal fidelity against 10
aligned real 65634-chassis MOCs (loaded transiently from external corpus),
and renders a matched side-by-side contact sheet via `bmshot`.
"""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

from PIL import Image, ImageDraw

from assembly_model.ldraw import LDrawLibrary
from car8.front_quarter import reference_error
from car8.quarter_benchmark import VALIDATION_VIEW, align_reference
from car8.quarter_views import CAMERAS, capture
from forge.brick_sdk import DEFAULT_BM_BIN, DEFAULT_LDRAW_DIR
from vehicle_builder.builder import build_vehicle
from vehicle_builder.idioms import compile_program
from vehicle_builder.program import IDIOM_SPECS, VehicleProgram, parse_program
from vehicle_builder.spec import Brief

REPO_ROOT = Path(__file__).resolve().parents[2]
PROGRAMS_DIR = REPO_ROOT / "samples" / "vehicle-builder" / "programs"
BASELINE_JSON = REPO_ROOT / "samples" / "vehicle-builder" / "coupe.json"
DEFAULT_CORPUS = Path("/Users/mac/Projects/BrickMotion-Data/MOC/cars8")
SHOT_BIN = REPO_ROOT / "native" / "build" / "render" / "bmshot"

# (slug, program_filename, reference_moc_filename, turn_180)
BENCHMARK_CASES: tuple[tuple[str, str, str, bool], ...] = (
    ("01_countach",      "01_countach_wedge.vprog",       "MOC-112790_Alex_Qwerty_Countach.io",                         False),
    ("02_350z",          "02_jdm_350z_coupe.vprog",       "MOC-91372_Alex_Qwerty_350z.io",                              False),
    ("03_s13",           "03_s13_drift_coupe.vprog",      "MOC-92545_Alex_Qwerty_s13.io",                               False),
    ("04_audi_r8",       "04_audi_r8_supercar.vprog",     "MOC-224735_Linse_Audi_R8_8wide_MOD.io",                      False),
    ("05_aston_db9",     "05_aston_db9_gt.vprog",         "MOC-257523_Linse_Aston_Martin_DB9_8wide_V1.io",              False),
    ("06_mustang_gt350", "06_mustang_gt350_muscle.vprog", "MOC-206640_Linse_Ford_Mustang_GT350R_8w_V1.io",              True),
    ("07_bmw_2002",      "07_bmw_2002_turbo.vprog",       "MOC-227030_Linse_BMW_2002_Turbo_MOD_8wide_V1.io",            False),
    ("08_audi_rs6",      "08_audi_rs6_avant_dtm.vprog",   "MOC-254453_Linse_Audi_RS6_Avant_DTM_8w_MOD_V1.io",           True),
    ("09_gto_conv",      "09_gto_convertible.vprog",      "MOC-162694_Linse_Pontiac_GTO_Convertible_8w_Dark_Purple.io", True),
    ("10_el_camino",     "10_el_camino_ute.vprog",        "MOC-229392_Linse_Chevy_El_Camino_mnie_8w_MOD_V1.io",         True),
)


def reuse_audit(programs: list[VehicleProgram]) -> dict[str, Any]:
    """Compute honest idiom-level and parameter-option-level reuse across the suite."""
    n = len(programs)
    idiom_cars: dict[str, set[str]] = {}
    option_cars: dict[str, set[str]] = {}
    idiom_calls: Counter[str] = Counter()

    for prog in programs:
        for call in prog.calls:
            idiom_cars.setdefault(call.idiom, set()).add(prog.name)
            idiom_calls[call.idiom] += 1
            spec = IDIOM_SPECS[call.idiom]
            for param, (kind, _) in spec.params.items():
                if kind in ("enum", "bool") and param in call.args:
                    opt_key = f"{call.idiom}.{param}={call.args[param]}"
                    option_cars.setdefault(opt_key, set()).add(prog.name)

    idiom_counts = {k: len(v) for k, v in sorted(idiom_cars.items())}
    option_counts = {k: len(v) for k, v in sorted(option_cars.items())}
    shared_3plus_idioms = [k for k, c in idiom_counts.items() if c >= 3]
    shared_2plus_options = [k for k, c in option_counts.items() if c >= 2]
    shared_3plus_options = [k for k, c in option_counts.items() if c >= 3]
    single_car_options = [k for k, c in option_counts.items() if c == 1]

    return {
        "program_count": n,
        "total_idioms_used": len(idiom_counts),
        "idioms_shared_ge3": len(shared_3plus_idioms),
        "idiom_reuse_ratio_ge3": round(len(shared_3plus_idioms) / max(1, len(idiom_counts)), 4),
        "idiom_car_coverage": idiom_counts,
        "idiom_total_invocations": dict(idiom_calls),
        "total_distinct_options": len(option_counts),
        "options_shared_ge2": len(shared_2plus_options),
        "options_shared_ge3": len(shared_3plus_options),
        "options_single_car_only": len(single_car_options),
        "option_reuse_ratio_ge2": round(len(shared_2plus_options) / max(1, len(option_counts)), 4),
        "single_car_options": single_car_options,
    }


def _parse_craft_metrics(gates: dict[str, Any]) -> tuple[float, float]:
    detail = gates.get("craft", {}).get("detail", "")
    m_snot = re.search(r"SNOT\s+(\d+)%", detail)
    m_half = re.search(r"half-stud\s+(\d+)%", detail)
    return (float(m_snot.group(1)) if m_snot else 0.0, float(m_half.group(1)) if m_half else 0.0)


def render_comparison_sheet(
    pairs: list[tuple[str, Path, Path]],
    out_path: Path,
    ldraw: Path,
    cell_w: int = 340,
    cell_h: int = 210,
) -> None:
    """Render 10 cars side-by-side: Reference MOC (3/4 + Side) vs Compiled .vprog (3/4 + Side)."""
    env = dict(os.environ, BM_LDRAW_DIR=str(ldraw))
    views = (
        ("Ref 3/4", "420,-200,-460", "0,-26,0"),
        ("Ref Side", "640,-55,0", "0,-26,0"),
        ("Compiled .vprog 3/4", "420,-200,-460", "0,-26,0"),
        ("Compiled .vprog Side", "640,-55,0", "0,-26,0"),
    )
    heading = 32
    label_h = 22
    sheet = Image.new("RGB", (4 * cell_w, heading + len(pairs) * (cell_h + label_h)), (246, 247, 249))
    draw = ImageDraw.Draw(sheet)
    draw.rectangle([0, 0, sheet.width, heading], fill=(22, 25, 32))
    for col_idx, (title, _, _) in enumerate(views):
        draw.text((col_idx * cell_w + 12, 8), title, fill=(240, 244, 248))

    with tempfile.TemporaryDirectory(prefix="vprog_sheet_") as tmp:
        tmp_dir = Path(tmp)
        for row_idx, (label, ref_ldr, gen_mpd) in enumerate(pairs):
            y0 = heading + row_idx * (cell_h + label_h)
            draw.rectangle([0, y0, sheet.width, y0 + label_h], fill=(232, 236, 242))
            draw.text((12, y0 + 4), label, fill=(24, 30, 42))
            models = (ref_ldr, ref_ldr, gen_mpd, gen_mpd)
            for col_idx, ((_, eye, tgt), model_path) in enumerate(zip(views, models)):
                png = tmp_dir / f"{row_idx}_{col_idx}.png"
                subprocess.run(
                    [str(SHOT_BIN), str(model_path), "--out", str(png), "--size", f"{cell_w}x{cell_h}",
                     "--eye", eye, "--target", tgt, "--detail", "0", "--lights-fixed"],
                    check=True, capture_output=True, text=True, env=env, timeout=90,
                )
                with Image.open(png) as im:
                    sheet.paste(im.convert("RGB"), (col_idx * cell_w, y0 + label_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)


def run_benchmark(
    out_dir: Path,
    *,
    corpus_dir: Path = DEFAULT_CORPUS,
    bm: Path = DEFAULT_BM_BIN,
    ldraw: Path = DEFAULT_LDRAW_DIR,
    skip_fidelity: bool = False,
    skip_render: bool = False,
    only: set[str] | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = [c for c in BENCHMARK_CASES if only is None or c[0] in only]
    programs: list[VehicleProgram] = []
    results: list[dict[str, Any]] = []

    # 1. Parse and compile all .vprog files
    parsed_cases = []
    for slug, prog_name, ref_name, turn in cases:
        prog_path = PROGRAMS_DIR / prog_name
        vp = parse_program(prog_path.read_text(), source=str(prog_path))
        brief = compile_program(vp)
        programs.append(vp)
        parsed_cases.append((slug, prog_path, vp, brief, ref_name, turn))

    # 2. Build & strictly certify each vehicle (parallel across 4 workers for speed)
    def _build_one(item: tuple[str, Path, VehicleProgram, Brief, str, bool]) -> dict[str, Any]:
        slug, prog_path, vp, brief, ref_name, turn = item
        car_out = out_dir / slug
        if car_out.exists():
            shutil.rmtree(car_out)
        t0 = time.perf_counter()
        rep = build_vehicle(brief, car_out, bm, ldraw)
        elapsed = round(time.perf_counter() - t0, 2)
        entry: dict[str, Any] = {
            "slug": slug,
            "name": vp.name,
            "program": str(prog_path),
            "reference_moc": ref_name,
            "accepted": rep["accepted"],
            "reason": rep.get("reason"),
            "attempts": len(rep.get("attempts", [])),
            "elapsed_s": elapsed,
            "telemetry": vp.telemetry(),
        }
        if rep["accepted"]:
            snot_pct, half_pct = _parse_craft_metrics(rep["gates"])
            entry.update(
                parts=rep["parts"],
                compression_ratio=round(rep["parts"] / max(1, vp.non_empty_lines), 2),
                certificate=rep["certificate"],
                snot_pct=snot_pct,
                half_stud_pct=half_pct,
                mpd=str(car_out / "vehicle.mpd"),
                dash_choice=rep["attempts"][-1]["features"].get("cockpit_dash", {}).get("choice"),
                beltline_choice=rep["attempts"][-1]["features"].get("side_beltline", {}).get("choice"),
            )
        else:
            entry["first_witness"] = str(rep.get("attempts", [{}])[0].get("witness", ""))[:600]
        return entry

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_build_one, parsed_cases))

    # 3. Build baseline v1 coupe once for head-to-head fidelity comparison
    baseline_out = out_dir / "_baseline_v1_coupe"
    if baseline_out.exists():
        shutil.rmtree(baseline_out)
    baseline_rep = build_vehicle(Brief.read(BASELINE_JSON), baseline_out, bm, ldraw)

    # 4. Measure multi-view silhouette + depth + normal round-trip fidelity against aligned real MOCs
    render_pairs: list[tuple[str, Path, Path]] = []
    if not skip_fidelity:
        library = LDrawLibrary(str(ldraw))
        cameras = (*CAMERAS, VALIDATION_VIEW)
        base_views = capture(baseline_out / "vehicle.mpd", library, cameras=cameras) if baseline_rep["accepted"] else None
        ref_stage = out_dir / "_aligned_refs"
        if ref_stage.exists():
            shutil.rmtree(ref_stage)
        ref_stage.mkdir(parents=True, exist_ok=True)

        for entry, (slug, _, _, _, ref_name, turn) in zip(results, parsed_cases):
            ref_src = corpus_dir / ref_name
            if not ref_src.exists() or not entry["accepted"]:
                continue
            ref_ldr = ref_stage / f"{slug}_ref.ldr"
            align_reference(ref_src, turn, ref_ldr)
            ref_views = capture(ref_ldr, library, cameras=cameras)
            gen_views = capture(Path(entry["mpd"]), library, cameras=cameras)

            fit_cams = [c.name for c in CAMERAS]
            ho_name = VALIDATION_VIEW.name
            v2_fit = reference_error({k: gen_views[k] for k in fit_cams}, {k: ref_views[k] for k in fit_cams})
            v2_ho = reference_error({ho_name: gen_views[ho_name]}, {ho_name: ref_views[ho_name]})
            entry["fidelity"] = {
                "fit": {k: round(v, 4) for k, v in v2_fit.items()},
                "fit_total": round(sum(v2_fit.values()), 4),
                "heldout": {k: round(v, 4) for k, v in v2_ho.items()},
                "heldout_total": round(sum(v2_ho.values()), 4),
            }
            if base_views is not None:
                v1_fit = reference_error({k: base_views[k] for k in fit_cams}, {k: ref_views[k] for k in fit_cams})
                v1_ho = reference_error({ho_name: base_views[ho_name]}, {ho_name: ref_views[ho_name]})
                entry["baseline_v1_fidelity"] = {
                    "fit_total": round(sum(v1_fit.values()), 4),
                    "heldout_total": round(sum(v1_ho.values()), 4),
                    "fit_outlines": round(v1_fit["outlines"], 4),
                    "heldout_outlines": round(v1_ho["outlines"], 4),
                }
                entry["fidelity_improvement_pct"] = round(
                    100.0 * (sum(v1_ho.values()) - sum(v2_ho.values())) / max(1e-6, sum(v1_ho.values())), 1
                )
            render_pairs.append(
                (
                    f"{slug}  |  {entry['parts']} pcs  |  cert {entry['certificate']['certified']}/{entry['certificate']['moves']}  |  held-out err {entry['fidelity']['heldout_total']:.3f} (v1: {entry.get('baseline_v1_fidelity', {}).get('heldout_total', 0):.3f})",
                    ref_ldr,
                    Path(entry["mpd"]),
                )
            )

        if not skip_render and render_pairs and SHOT_BIN.exists():
            render_comparison_sheet(render_pairs, out_dir / "comparison_10cars.png", ldraw)

    accepted = [r for r in results if r["accepted"]]
    summary = {
        "total": len(results),
        "certified_count": len(accepted),
        "certified_rate": round(len(accepted) / max(1, len(results)), 4),
        "avg_parts": round(sum(r["parts"] for r in accepted) / max(1, len(accepted)), 1),
        "avg_non_empty_lines": round(sum(r["telemetry"]["non_empty_lines"] for r in results) / max(1, len(results)), 1),
        "avg_compression_ratio": round(sum(r["compression_ratio"] for r in accepted) / max(1, len(accepted)), 2),
        "avg_snot_pct": round(sum(r["snot_pct"] for r in accepted) / max(1, len(accepted)), 1),
        "avg_v2_heldout_err": round(
            sum(r["fidelity"]["heldout_total"] for r in accepted if "fidelity" in r)
            / max(1, sum("fidelity" in r for r in accepted)),
            4,
        ) if any("fidelity" in r for r in accepted) else None,
        "avg_v1_heldout_err": round(
            sum(r["baseline_v1_fidelity"]["heldout_total"] for r in accepted if "baseline_v1_fidelity" in r)
            / max(1, sum("baseline_v1_fidelity" in r for r in accepted)),
            4,
        ) if any("baseline_v1_fidelity" in r for r in accepted) else None,
        "avg_v2_fit_outlines": round(
            sum(r["fidelity"]["fit"]["outlines"] for r in accepted if "fidelity" in r)
            / max(1, sum("fidelity" in r for r in accepted)),
            4,
        ) if any("fidelity" in r for r in accepted) else None,
        "avg_v1_fit_outlines": round(
            sum(r["baseline_v1_fidelity"]["fit_outlines"] for r in accepted if "baseline_v1_fidelity" in r)
            / max(1, sum("baseline_v1_fidelity" in r for r in accepted)),
            4,
        ) if any("baseline_v1_fidelity" in r for r in accepted) else None,
    }
    report = {
        "summary": summary,
        "reuse_audit": reuse_audit(programs),
        "baseline_v1": {
            "accepted": baseline_rep["accepted"],
            "parts": baseline_rep.get("parts"),
            "certificate": baseline_rep.get("certificate"),
        },
        "cars": results,
    }
    (out_dir / "scorecard.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=REPO_ROOT / ".cache" / "vprog_bench" / "run1")
    ap.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    ap.add_argument("--bm", type=Path, default=DEFAULT_BM_BIN)
    ap.add_argument("--ldraw", type=Path, default=DEFAULT_LDRAW_DIR)
    ap.add_argument("--skip-fidelity", action="store_true")
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--only", help="comma-separated list of slugs to run")
    args = ap.parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    report = run_benchmark(
        args.out.resolve(),
        corpus_dir=args.corpus.resolve(),
        bm=args.bm.resolve(),
        ldraw=args.ldraw.resolve(),
        skip_fidelity=args.skip_fidelity,
        skip_render=args.skip_render,
        only=only,
    )
    print(json.dumps(report["summary"], indent=2))
    print("Reuse audit:", json.dumps(report["reuse_audit"], indent=2))
    for car in report["cars"]:
        status = f"PASS {car['parts']:3d} pcs cert={car['certificate']['certified']}/{car['certificate']['moves']}" if car["accepted"] else f"FAIL ({car['reason']})"
        extra = ""
        if "fidelity" in car:
            extra = f" | heldout={car['fidelity']['heldout_total']:.3f} (v1={car.get('baseline_v1_fidelity', {}).get('heldout_total', 0):.3f}, {car.get('fidelity_improvement_pct', 0):+.1f}%)"
        print(f"  {car['slug']:18s} {status}{extra}")
        if not car["accepted"]:
            print("    witness:", car.get("first_witness", "")[:350])
    return 0 if report["summary"]["certified_count"] == report["summary"]["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
