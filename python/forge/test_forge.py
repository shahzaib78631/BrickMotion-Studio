#!/usr/bin/env python3
"""Comprehensive pytest suite for BrickMotion Forge (Phases 1–4).

Run:
    python/.venv/bin/pytest -v python/forge/test_forge.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient, ForgeError, mat_mul, rot_x, rot_y, rot_z  # noqa: E402
from forge.mcp_server import ForgeMcpServer  # noqa: E402
from forge.motif_miner import MotifLibrary  # noqa: E402
from forge.orchestrator import ForgeOrchestrator, LocalHybridProvider  # noqa: E402
from forge.part_dict import PartDictionary  # noqa: E402
from forge.surface_solver import (  # noqa: E402
    MeshSurface,
    ParametricLoftSurface,
    SurfaceSolveOptions,
    SurfaceSolver,
    generate_supercar_obj,
)


@pytest.fixture(scope="module")
def forge_client():
    with ForgeClient() as client:
        yield client


def test_phase1_server_checkpoint_rollback_and_hinge_beam(forge_client: ForgeClient):
    asm = Assembly(forge_client, palette="hot_rod", check_overlaps=True, check_colours=True)
    asm.root("3035", (0.0, 0.0, 0.0), rot="r0", color="structure", name="base")
    snap = asm.checkpoint()
    asm.place("3022", (0.0, -8.0, 0.0), rot="r0", color="primary", name="top")
    assert len(asm.pieces()) == 2
    assert asm.rollback(snap) == 1
    assert len(asm.pieces()) == 1

    # Transaction auto-rollback on error
    with pytest.raises(ForgeError):
        with asm.transaction():
            asm.place("3022", (0.0, -8.0, 0.0), rot="r0", color="primary")
            # Intentionally invalid floating placement
            asm.place("3022", (500.0, -500.0, 500.0), rot="r0", color="primary", strict=True)
    assert len(asm.pieces()) == 1

    # Hinged beam with flush-stop -> 0 pivots!
    asm.hinge_beam("base", (50.0, 0.0, -10.0), angle_deg=45.0, length_studs=4, color="primary", mirror_x=True)
    rep = asm.verify(keepouts=False)
    assert rep.passed, rep.summary()
    assert rep.gates["pivots"]["faults"] == 0
    assert rep.gates["overlaps"]["faults"] == 0


def test_phase1_keel_spine_and_icons_bbs_axle(forge_client: ForgeClient):
    asm = Assembly(forge_client, palette="hot_rod", check_overlaps=True, check_colours=True)
    placed = asm.build_keel_spine(100, -240, 240, y_floor=0)
    assert len(placed) >= 10
    # Mount front & rear live Icons BBS wheels (`56145` + `44309` + `37195` + `98138`!)
    out_pz = [0.0, 0.0, 1.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0]
    out_mz = [0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0]
    cap_r = [0.0, -1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    for za in (-160.0, 160.0):
        asm.batch([
            {"op": "place", "part": "3700", "pos": [70.0, -32.0, za], "rot": "r1", "colour": "structure"},
            {"op": "place", "part": "3700", "pos": [90.0, -32.0, za], "rot": "r1", "colour": "structure"},
            {"op": "place", "part": "3705", "pos": [90.0, -22.0, za], "rot": "r0", "colour": 0},
            {"op": "place", "part": "56145", "pos": [130.0, -22.0, za], "rot": out_pz, "colour": 4},
            {"op": "place", "part": "44309", "pos": [130.0, -22.0, za], "rot": out_pz, "colour": 0},
            {"op": "place", "part": "37195", "pos": [146.0, -22.0, za], "rot": out_mz, "colour": 179},
            {"op": "place", "part": "98138", "pos": [154.0, -22.0, za], "rot": cap_r, "colour": 0},
        ], mirror_x=True, atomic=True, strict=True)
    rep = asm.verify(keepouts=True)
    assert rep.passed, rep.summary()
    assert rep.gates["connected"]["pass"]
    assert rep.gates["keepout"]["pass"]
    assert rep.gates["stability"]["pass"]


def test_phase2_motif_library_coverage_and_search():
    lib = MotifLibrary.load_default()
    assert len(lib.motifs) >= 500
    assert "14-19w" in lib.meta["scales"]
    assert "6-9w" in lib.meta["scales"]
    hits_hl = lib.search("headlight snot", role="headlight_pod", top_k=5)
    assert len(hits_hl) >= 3
    assert hits_hl[0]["snot_ratio"] > 0.0
    hits_st = lib.search("steering", role="steering_column", scale="14-19w", top_k=3)
    assert len(hits_st) >= 1


def test_phase3_part_dictionary_normals_and_colours():
    pd = PartDictionary.load_default()
    assert len(pd.parts) >= 300
    s11477 = pd.get("11477")
    assert s11477 is not None
    assert s11477["category"] == "curved_slope"
    assert 15.0 <= s11477["slope_deg"] <= 30.0
    assert s11477["surface_normal"][2] < -0.2  # Low lip faces -Z!
    assert pd.supports_colour("37195", 179)
    assert not pd.supports_colour("37195", 4)  # 37195 is only legal in Flat Silver 179!


def test_phase3_obj_mesh_and_loft_surface_solver(forge_client: ForgeClient, tmp_path: Path):
    # Test 3D .obj mesh -> SNOT + curved-slope LEGO
    obj_path = generate_supercar_obj(tmp_path / "mini_gt.obj", width_studs=10, length_studs=22)
    surf = MeshSurface.from_file(obj_path, width_studs=10, auto_wheel_wells=False).sample()
    assert surf.valid.sum() >= 140
    asm = Assembly(forge_client, palette="rosso", check_overlaps=True, check_colours=True)
    stats = SurfaceSolver().solve(asm, surf, SurfaceSolveOptions(add_rear_wing=False))
    rep = asm.verify(keepouts=False)
    assert stats["top_slopes"] >= 20
    assert stats["snot_skin_pieces"] >= 4
    assert rep.passed, rep.summary()

    # Test built-in zero-dependency ParametricLoftSurface
    loft_grid = ParametricLoftSurface(width_studs=8, length_studs=18, body_height_plates=8).sample()
    assert loft_grid.valid.sum() >= 80


def test_phase4_orchestrator_local_end_to_end(forge_client: ForgeClient, tmp_path: Path):
    orch = ForgeOrchestrator(forge_client, provider=LocalHybridProvider())
    bp = orch.plan_blueprint("10-wide red cyber supercar")
    bp.width_studs = 10
    bp.length_studs = 22
    bp.body_height_plates = 9
    bp.axles = []  # Fast compact unit test without heavy wheel render overhead
    bp.add_rear_wing = False
    res = orch.create("10-wide red cyber supercar", tmp_path, blueprint=bp, max_critique_rounds=1, keepouts=False)
    assert res.report.passed, res.report.summary()
    assert res.mpd_path.exists()
    assert res.xml_path.exists()
    assert res.sheet_path.exists()
    assert res.blueprint_path.exists()


def test_phase1_mcp_server_dispatch():
    srv = ForgeMcpServer()
    try:
        r_info = srv.dispatch_tool("forge_part_info", {"part": "56145"})
        assert r_info["ok"]
        r_motifs = srv.dispatch_tool("forge_search_motifs", {"query": "headlight", "role": "headlight_pod", "top_k": 3})
        assert r_motifs["ok"] and r_motifs["count"] >= 1
        r_rst = srv.dispatch_tool("forge_reset", {"palette": "hot_rod"})
        assert r_rst["ok"]
        r_p = srv.dispatch_tool("forge_place", {"is_root": True, "part": "3022", "pos": [0, 0, 0], "color": "primary"})
        assert r_p["ok"]
        r_v = srv.dispatch_tool("forge_verify", {"keepouts": False})
        assert r_v["ok"] and r_v["pass"]
    finally:
        srv.client.close()
