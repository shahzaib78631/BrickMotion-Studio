import csv
import json
from pathlib import Path

import numpy as np
import pytest

from brickgen.native import ROOT
from brickgen.part_catalog import LIBRARY
from brickgen.sculptor import compile_project
from brickgen.sculptor_export import BM_BIN
from brickgen.sculptor_geometry import crop_mesh


FIXTURE = ROOT / "samples" / "sculptor" / "museum-bust.json"


def test_crop_keeps_crossing_triangles_without_internal_vertices():
    triangle = np.array([[[-4, -2, 0], [4, -2, 0], [0, 6, 0]]], dtype=float)
    bounds = np.array([[-1, -1, -1], [1, 1, 1]])
    clipped = crop_mesh(triangle, bounds)
    assert np.all((clipped >= bounds[0]) & (clipped <= bounds[1]))
    area = np.linalg.norm(np.cross(clipped[:, 1] - clipped[:, 0], clipped[:, 2] - clipped[:, 0]), axis=1).sum() / 2
    assert area == pytest.approx(4)


def _placements(report):
    return {row["name"]: [(step["part"], step["color"], step["pose"]) for step in row["additions"]]
            for row in report["regions"]}


def test_sculptor_certifies_the_bust_and_rechecks_locked_regions(tmp_path):
    if not BM_BIN.is_file() or not (LIBRARY / "parts" / "87087.dat").is_file():
        pytest.skip("Requires the native planner and LDraw library")
    output = tmp_path / "first"
    limits = {"beam_width": 3, "pose_budget": 72, "extension_budget": 192}
    original = compile_project(FIXTURE, output, **limits)
    assert original["status"] == "built"
    assert all(row["filled"] and row["fit"] >= row["min_fit"] for row in original["regions"])
    assert original["assembly_plan"]["certified"]
    assert set(original["files"]) == {"mpd", "ldr", "materials", "plan", "instructions", "preview"}
    assert all((output / filename).is_file() for filename in original["files"].values())
    with (output / original["files"]["materials"]).open(newline="") as stream:
        assert sum(int(row["quantity"]) for row in csv.DictReader(stream)) == original["static_check"]["n_pieces"]

    project = json.loads(FIXTURE.read_text())
    project["mesh"] = str(FIXTURE.parent / project["mesh"])
    next(row for row in project["regions"] if row["name"] == "left-eye")["parts"] = ["3070b"]
    revision = tmp_path / "revision.json"
    revision.write_text(json.dumps(project))
    revised = compile_project(revision, tmp_path / "second", revise_from=output / "report.json",
                              revise=["left-eye"], **limits)
    assert revised["status"] == "built" and revised["assembly_plan"]["certified"]
    before, after = _placements(original), _placements(revised)
    assert before.pop("left-eye") != after.pop("left-eye")
    assert before == after


def test_sculptor_reports_a_required_region_failure_without_publishing_models(tmp_path):
    if not BM_BIN.is_file() or not (LIBRARY / "parts" / "87087.dat").is_file():
        pytest.skip("Requires the native planner and LDraw library")
    project = json.loads(FIXTURE.read_text())
    project["mesh"] = str(FIXTURE.parent / project["mesh"])
    project["regions"] = [project["regions"][0]]
    project["regions"][0]["parts"] = ["no-such-sculptor-part"]
    path = tmp_path / "impossible.json"
    path.write_text(json.dumps(project))
    output = tmp_path / "output"
    report = compile_project(path, output)
    assert report["status"] == "no_solution_within_budget"
    assert report["search"][0]["retained_states"] == 0
    assert list(output.iterdir()) == [output / "report.json"]
