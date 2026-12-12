from dataclasses import replace

import numpy as np
import pytest

from car8.flatten import read
from car8.front_quarter import compile_recipe, measure_beltline, native_check, reference_error
from car8.quarter_benchmark import align_reference
from car8.quarter_views import CAMERAS, project


GT_LOG = """built      212 pieces (69 unique lots), 713 mates in 4114 ms -> car.mpd
connected  hard PASS faults 0   suppressed 0   1 groups, main 212 pieces
overlaps   hard PASS faults 0   suppressed 0   0 overlaps (0 duplicates)
pivots     hard PASS faults 0   suppressed 12  47 freedoms
keepout    hard PASS faults 0   suppressed 0   4 volumes
craft      hard PASS faults 0   suppressed 0   SNOT 15%
stability  soft PASS faults 0   suppressed 0   stands yes
certify    soft PASS faults 0   suppressed 0   222 of 222 moves certified
verdict    PASS
"""


@pytest.mark.parametrize("log, failure", [
    (GT_LOG, None),
    (GT_LOG.replace("222 of 222", "221 of 222"), "complete assembly certificate"),
    (GT_LOG.replace("4 volumes", "0 volumes"), "four wheel keep-outs"),
    (GT_LOG.replace("stability  soft PASS", "stability  soft FAIL"), "stability"),
    (GT_LOG.replace("suppressed 0   0 overlaps", "suppressed 2   2 overlaps"), "collision suppression"),
])
def test_native_report_requires_physical_gates_even_on_overall_pass(log, failure):
    pieces, moves, error = native_check(log)
    assert (pieces, moves) == (212, 222)
    if failure:
        assert failure in error
    else:
        assert error is None


def test_recipe_replaces_only_the_named_slot_and_fails_on_duplicate_marker():
    slot = "  # front-quarter begin headlights\n  stock lens\n  # front-quarter end headlights\n"
    recipe = f"mirror {{\n{slot}  keep shoulder\n}}\n"
    assert compile_recipe(recipe, "headlights", "other lens\n") == "mirror {\n  other lens\n  keep shoulder\n}\n"
    with pytest.raises(ValueError, match="one ordered"):
        compile_recipe(recipe + slot, "headlights", "other lens")

    root = "# front-quarter begin dashboard\nstock\n# front-quarter end dashboard\n"
    assert compile_recipe(root, "dashboard", "narrower dash") == "narrower dash\n"


def test_aligned_maps_detect_normals_inside_an_unchanged_outlined_region():
    tri = np.array([[[-5, -5, -50], [5, -5, -50], [-5, 5, -50]]], dtype=float)
    view = project((tri, np.array([47])), CAMERAS[0])
    visible = view.visible
    assert visible.any()
    assert np.allclose(view.coordinate(2)[visible], -50)
    assert np.allclose(view.normals[visible], [0, 0, -1])

    normals = view.normals.copy()
    normals[visible] = [0, -1, 0]
    changed = replace(view, normals=normals)
    assert reference_error({"Front": view}, {"Front": view}) == {"outlines": 0, "depth": 0, "normals": 0}
    assert reference_error({"Front": changed}, {"Front": view}) == {"outlines": 0, "depth": 0, "normals": 0.5}


def test_beltline_accepts_near_backing_and_rejects_distant_surfaces(monkeypatch, tmp_path):
    from car8 import front_quarter

    def two_sides(model, library, cell, cameras):
        def panel(side_x):
            return [[[side_x, -24, -60], [side_x, -20, -60], [side_x, -24, 40]],
                    [[side_x, -20, -60], [side_x, -24, 40], [side_x, -20, 40]]]

        geometry = (np.array(panel(52) + panel(-20), dtype=float), np.zeros(4))
        return {camera.name: project(geometry, camera, cell) for camera in cameras}

    monkeypatch.setattr(front_quarter, "capture", two_sides)
    sides = measure_beltline(tmp_path / "mock.mpd", None)
    assert sides["right"] == {"rays": 400, "backed": 400, "through": 0}
    assert sides["left"] == {"rays": 400, "backed": 0, "through": 0}


def test_benchmark_aligns_reference_rigidly_about_chassis(tmp_path):
    source, aligned = tmp_path / "reference.mpd", tmp_path / "aligned.mpd"
    source.write_text("0 FILE reference.ldr\n"
                      "1 72 40 -24 20 0 0 1 0 1 0 -1 0 0 65634.dat\n"
                      "1 47 240 -44 -30 0 0 1 0 1 0 -1 0 0 3022.dat\n")
    align_reference(source, True, aligned)
    files, order = read(aligned)
    base, lamp = files[order[0]]
    assert np.allclose(base[1], [0, 0, 0])
    assert np.allclose(lamp[1], [-50, -20, -200])
    assert np.allclose(lamp[2], np.diag([-1, 1, -1]))
