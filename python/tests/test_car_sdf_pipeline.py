"""End-to-end automated verification of the 5-pillar Target->Solve->Certify->Critic car pipeline.

Covers:
1. C++20 CarSdf DNA synthesis, 4-LDU surface sampling, batch eval, and Stage-0 blueprint sheet.
2. BrickBuild local-frame `subassembly(name, origin, rot, mirror_x)` + LDraw MPD submodel export.
3. SnotSkeletonRouter interior connector bridging (disconnected patch -> groups == 1, overlaps == 0).
4. GreebleMacroLibrary loaded from MOC-mined `native/data/forge/greeble_macros.json`.
5. ShellSolver beam-search sculpted placement over the 4-LDU SDF isosurface.
6. Upgraded `brickgen.cars.body.build_body` (shell-solved, zero overlaps, 1 group, stands, <40% slabs).
7. Verifiable RL/GRPO rewards (`dpo.py`) and SDF rerank rejection gate (`generate.py`, mean > 3.5 LDU).
8. Retrieval-then-edit DNA seeding & structured defect critic (`agent_builder.py`).
9. 10-Car Decision Test scorecard gate validation (`output/decision_test_10cars/scorecard.json`).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from brickgen.agent_builder import (
    FOUR_PASS_CAR_PLAN,
    compute_structured_defects,
    retrieve_dna_seed,
)
from brickgen.bricklayer import BrickBuild
from brickgen.car_pipeline import find_dna
from brickgen.cars.body import build_body
from brickgen.cars.chassis import build_chassis
from brickgen.cars.design import COUNTACH_LP400, design_from_dict
from brickgen.cars.engine import build_engine
from brickgen.cars.interior import build_interior
from brickgen.cars.kit import CarKit
from brickgen.dpo import compute_verifiable_reward, grpo_group_advantages
from brickgen.generate import GeneratedModel, score_model_against_car_sdf
from brickgen.greeble_miner import GreebleMacroLibrary
from brickgen.native import BrickGenNative
from brickgen.shell_solver import ShellSolveConfig, ShellSolver
from brickgen.snot_router import SnotSkeletonRouter

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_pillar1_car_sdf_dna_sampling_and_diagnostics(tmp_path: Path) -> None:
    dna = find_dna("Porsche 911 GT3")
    with BrickBuild(title="SDF Smoke") as b:
        res = b.native.set_car_sdf({"dna": dna, "scale": "8w"})
        assert "params" in res
        p = res["params"]
        assert p["z_rear"] > p["z_front"]
        assert p["z_rear_axle"] > p["z_front_axle"]

        surf = b.native.sample_car_sdf_surface(grid_step_ldu=4.0, half_x_only=True)
        pts = surf["pos"]
        norms = surf["normal"]
        assert len(pts) > 1000
        assert pts.shape == (len(pts), 3)
        assert norms.shape == (len(pts), 3)

        # Evaluate SDF back on sampled surface points -> should sit tightly on the zero isosurface!
        sample_pts = pts[:200]
        ev = b.native.eval_car_sdf_batch(sample_pts)
        f_vals, n_vals, zones = ev["dist"], ev["normal"], ev["zone"]
        assert f_vals.shape == (200,)
        assert n_vals.shape == (200, 3)
        assert zones.shape == (200,)
        assert float(np.mean(np.abs(f_vals))) < 1.0

        # Render Stage-0 8-panel blueprint sheet
        sheet_png = tmp_path / "stage0.png"
        b.native.render_car_sdf_sheet(sheet_png, title="UNIT TEST SDF")
        assert sheet_png.exists() and sheet_png.stat().st_size > 10_000


def test_pillar2_subassembly_local_frame_and_mpd_export(tmp_path: Path) -> None:
    with BrickBuild(title="SubAssembly Frame Test") as b:
        with b.subassembly("chassis_base"):
            b.place("3020", 0, x=0.0, y=1, z=0.0, yaw=0, tag="base")

        # Local-frame translated + mirrored subassembly
        with b.subassembly("mirror_pods", origin=(0.0, 2.0, 0.0), rot=(0.0, 0.0, 0.0), mirror_x=True):
            b.place("3023", 4, x=1.5, y=0, z=0.0, yaw=90, tag="pod")

        chk = b.native.check()
        assert chk.overlaps == 0
        assert chk.groups == 1
        assert chk.pieces == 3  # 1 base + 2 mirrored pods

        mpd = b.to_mpd()
        assert "0 FILE chassis_base.ldr" in mpd
        assert "0 FILE mirror_pods.ldr" in mpd
        assert "1 16 0 0 0 1 0 0 0 1 0 0 0 1 chassis_base.ldr" in mpd
        mpd_file = b.save_mpd(tmp_path / "sub_test.mpd")
        assert mpd_file.exists()


def test_pillar3_snot_skeleton_router_bridges_detached_patch() -> None:
    with BrickBuild(title="SNOT Router Test") as b:
        b.native.set_car_sdf({"preset": "speed_champ_8w_gt"})
        # Grounded interior spine at y=2..4 (well inside f(p) < -8 LDU)
        b.place("3020", 72, x=0.0, y=2, z=0.0, yaw=0, tag="spine")
        b.place("3020", 72, x=0.0, y=3, z=0.0, yaw=0, tag="spine")
        # Deliberately detached upper skin patch 1 brick (3p) above the spine (`y = 7`)
        b.place("3020", 4, x=0.0, y=7, z=0.0, yaw=0, tag="floating_skin")

        chk_before = b.native.check()
        assert chk_before.groups == 2

        router = SnotSkeletonRouter(structure_color=72)
        res = router.route_disconnected(b)
        chk_after = b.native.check()
        assert chk_after.overlaps == 0
        assert chk_after.groups == 1
        assert res.final_groups == 1


def test_pillar3_greeble_macro_library_loaded() -> None:
    lib = GreebleMacroLibrary()
    assert (REPO_ROOT / "native" / "data" / "forge" / "greeble_macros.json").exists()
    assert isinstance(lib.macros, dict)
    assert len(lib.macros) >= 6
    assert "headlight_pod" in lib.macros
    assert "taillight_bar" in lib.macros


def test_pillar2_shell_solver_sculpted_placement() -> None:
    with BrickBuild(title="ShellSolver Test") as b:
        b.native.set_car_sdf({"preset": "speed_champ_8w_gt"})
        # Seed a grounded hood subframe inside the SDF so ShellSolver has studs to sculpt onto
        b.place("3020", 4, x=0.0, y=6, z=-6.0, yaw=0, tag="hood_sub")
        b.place("3020", 4, x=0.0, y=7, z=-6.0, yaw=0, tag="hood_sub")

        before = b.native.check().pieces
        solver = ShellSolver(
            config=ShellSolveConfig(
                grid_step_ldu=6.0,
                max_steps=4,
                beam_width=3,
                max_protrusion_ldu=8.0,
                mirror_x=True,
                flip_z=False,
            )
        )
        res = solver.solve(b, {"primary": 4, "secondary": 0, "trim": 72}, include_support_pass=False)
        chk = b.native.check()
        assert chk.overlaps == 0
        assert chk.pieces >= before
        assert res.surfels_total > 100


def test_pillar2_upgraded_cars_body_certified() -> None:
    kit = CarKit()
    design = design_from_dict(COUNTACH_LP400)
    with BrickBuild(title="Countach Shell Test") as b:
        kit.verify(b.native)
        build_chassis(b, design, kit)
        build_interior(b, design, kit)
        build_engine(b, design, kit)
        build_body(b, design, kit, use_shell_solver=True)
        rep = b.validate()
        diag = b.diagnose_sdf(max_err_gate=12.0, flip_z=True)
    assert rep.check.overlaps == 0
    assert rep.check.groups == 1
    assert rep.check.stands is True
    assert float(diag["slab_volume_pct"]) < 40.0
    assert int(diag["distinct_families"]) >= 8


def test_pillar5_verifiable_grpo_reward_and_sdf_rerank_gate() -> None:
    r_good = compute_verifiable_reward(
        certified=True,
        stands=True,
        groups=1,
        mean_sdf_ldu=3.2,
        exposed_studs=2.0,
        part_entropy=2.8,
        curved_ratio=0.35,
        collinear_run=4,
    )
    r_bad = compute_verifiable_reward(
        certified=False,
        stands=False,
        groups=4,
        mean_sdf_ldu=12.5,
        exposed_studs=9.0,
        part_entropy=1.0,
        curved_ratio=0.05,
        collinear_run=10,
    )
    assert r_good > r_bad + 100.0
    adv = grpo_group_advantages([r_good, r_bad, (r_good + r_bad) * 0.5])
    assert abs(float(np.mean(adv))) < 1e-5
    assert float(adv[0]) > 0.0 and float(adv[1]) < 0.0

    # Verify SDF rejection gate (`max_sdf_err = 3.5 LDU`) in `generate.py`
    native = BrickGenNative()
    # A single 2x4 brick alone has huge SDF error vs a full 8-wide car SDF -> must be rejected!
    gm = GeneratedModel(
        prompt="gt car",
        stems=["3001"],
        colors=[4],
        matrices=[np.array([[1, 0, 0, 0], [0, 1, 0, -24], [0, 0, 1, 0], [0, 0, 0, 1]], dtype=np.float64)],
        check=native.check(),
        seconds=0.01,
        rollbacks=0,
    )
    diag = score_model_against_car_sdf(native, gm, car_sdf={"preset": "speed_champ_8w_gt"}, max_sdf_err=3.5)
    assert gm.mean_sdf_err > 3.5
    assert gm.sdf_rejected is True
    assert diag["mean_sdf_err_ldu"] == pytest.approx(gm.mean_sdf_err, abs=1e-3)


def test_pillar4_dna_seed_retrieval_and_structured_defects() -> None:
    assert len(FOUR_PASS_CAR_PLAN) == 4
    seed = retrieve_dna_seed("Porsche 911 GT3 supercar", scale="8w")
    assert seed is not None
    assert "raw_dna" in seed and "car_sdf_spec" in seed

    with BrickBuild(title="Defect Critic Smoke") as b:
        b.place("3020", 4, x=0.0, y=2, z=0.0, yaw=0)
        defects = compute_structured_defects(b, car_sdf_spec=seed["car_sdf_spec"])
        for key in (
            "mean_sdf_error",
            "worst_zone",
            "exposed_studs_pct",
            "part_entropy",
            "max_collinear_run",
            "groups",
            "overlaps",
            "stands",
        ):
            assert key in defects


def test_decision_test_10cars_scorecard_all_pass() -> None:
    sc_path = REPO_ROOT / "output" / "decision_test_10cars" / "scorecard.json"
    if not sc_path.exists():
        pytest.skip("10-car Decision Test scorecard not yet generated")
    sc = json.loads(sc_path.read_text())
    assert sc["total"] == 10
    assert sc["passed"] == 10, f"Only {sc['passed']}/10 passed!"
    for car in sc["cars"]:
        assert car["decision_pass"] is True, f"{car['slug']} failed Decision Test!"
        assert car["overlaps"] == 0
        assert car["groups"] == 1
        assert car["stands"] is True
        assert car["mean_sdf_err_ldu"] < 8.0
        assert car["distinct_families"] >= 8
        assert car["slab_volume_pct"] < 40.0
        assert car["curved_pct"] >= 25.0
