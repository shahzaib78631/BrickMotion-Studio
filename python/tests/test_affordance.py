import json
from contextlib import closing
from dataclasses import replace

import numpy as np
import pytest

from brickgen.affordance_benchmark import DEFAULT_CASES, meets_expectation, run_case
from brickgen.affordance_experiments import placement_features
from brickgen.affordance_intent import SurfaceProbe, SurfaceTarget, compile_surface
from brickgen.native import BrickGenNative
from brickgen.part_catalog import LIBRARY
from brickgen.part_search import target_from_mesh
from brickgen.sculptor_patch import PatchView


def _panel(x0, x1, depth):
    return np.array([[[x0, 0, depth], [x1, 0, depth], [x1, 4, depth]],
                     [[x0, 0, depth], [x1, 4, depth], [x0, 4, depth]]], dtype=float)


def test_surface_requires_new_visible_coplanar_area():
    target = SurfaceTarget("front", 0, (0, 4, 0, 4), 10)
    context = np.concatenate([_panel(0, 4, 2), _panel(0, 2, -1)])
    probe = SurfaceProbe(target, context)

    assert probe.measure(_panel(0, 4, 0))[0] == 8
    assert probe.measure(_panel(0, 4, 2))[0] == 0
    tilted = _panel(0, 4, 0)
    tilted[:, :, 2] = tilted[:, :, 0] / 100
    assert probe.measure(tilted)[0] == 0

    stepped = np.concatenate([_panel(0, 2, 0), _panel(2, 4, 0.2)])
    assert SurfaceProbe(target, _panel(0, 4, 2)).measure(stepped)[0] == 8


def test_surface_envelope_subtracts_growth_at_both_ends():
    target = SurfaceTarget("front", 0, (0, 4, 0, 4), 1, max_growth_ldu=(0, 0, 2))
    probe = SurfaceProbe(target, _panel(0, 4, 2))
    assert probe.measure(_panel(-1, 3, 0)) == (0, (1, 0, 2))
    assert probe.measure(_panel(1, 5, 0)) == (0, (1, 0, 2))
    assert probe.measure(_panel(0, 4, 0)) == (16, (0, 0, 2))


def test_mesh_patch_scores_depth_against_the_unmoved_support():
    panel = _panel(0, 4, 0)
    view = target_from_mesh(panel, "front")
    support = np.concatenate([_panel(0, 4, 2), _panel(0, 2, -1)])
    probe = PatchView(view, PatchView.depths(view, support))
    fit = probe.evaluate(panel, 4)
    assert 0 < fit["mask_iou"] < 1
    assert fit["mean_depth_error_ldu"] == 0
    assert probe.evaluate(panel + [0, 0, 1], 4)["score"] < fit["score"]
    assert probe.evaluate(panel + [0, 0, 3], 4)["score"] == 0


def test_legacy_features_depend_on_the_actual_pose():
    descriptor = np.zeros(13)
    host = np.eye(4)
    near = placement_features(descriptor, descriptor, np.zeros(10), host, host)
    moved = host.copy()
    moved[0, 3] = 20
    far = placement_features(descriptor, descriptor, np.zeros(10), host, moved)
    np.testing.assert_array_equal(far[-3:] - near[-3:], [1, 0, 0])


def test_heldout_identities_are_excluded_in_both_roles():
    pytest.importorskip("torch")
    from brickgen.affordance_net import split_parts

    parts = list("abcde")
    candidate, host = np.indices((5, 5)).reshape(2, -1)
    train, validation, test, validation_parts = split_parts(parts, candidate, host, ["e"])
    assert test.tolist() == ((candidate == 4) | (host == 4)).tolist()
    validation_id = parts.index(validation_parts[0])
    assert not np.any(np.isin(candidate[train], [4, validation_id]))
    assert not np.any(np.isin(host[train], [4, validation_id]))
    assert (train.astype(int) + validation + test == 1).all()


def test_compile_exports_only_matching_native_placements(tmp_path):
    if not (LIBRARY / "parts/3069b.dat").exists():
        pytest.skip("Requires the workspace LDraw library")
    out = tmp_path / "report.json"
    parts = ["3069b", "3004", "3023"]
    target = SurfaceTarget("top", -16, (-20, 20, -10, 10), 120, (0, 12, 0), require_standing=True)

    result = compile_surface(target, "3023", parts, out)
    assert result["status"] == "matched"
    assert not result["connector_baseline"]["matches_target"]
    best = result["solutions"][0]
    assert best["part"] == "3069b"
    assert best["patch_area_ldu2"] == 800
    model = out.parent / best["model"]
    with closing(BrickGenNative()) as engine:
        data = engine.load_model(model, check_overlaps=True, check_stability=True)
        assert data["ok"] and data["n_pieces"] == 2 and data["groups"] == 1

    second = compile_surface(replace(target, depth_ldu=-24), "3023", parts, out, context=model)
    assert len(second["context"]) == 2
    result = compile_surface(replace(target, depth_ldu=-100), "3023", parts, out)
    assert result["status"] == "no_match_within_budget"
    assert json.loads(out.read_text())["solutions"] == []


@pytest.mark.parametrize("name", ["bracket-and-tile", "covered-mount"])
def test_two_step_search_checks_insertion_with_context_fixed(tmp_path, name):
    if not (LIBRARY / "parts/99780.dat").exists():
        pytest.skip("Requires the workspace LDraw library")
    case = next(case for case in json.loads(DEFAULT_CASES.read_text()) if case["name"] == name)
    out = tmp_path / "report.json"
    report = run_case(case, DEFAULT_CASES.parent, out, pose_budget=512, extension_budget=32)
    assert meets_expectation(case, report)
    assert report["search"]["extensions"]["poses"] == 32
    assert report["connector_baseline"]["search"]["poses"] == 32

    if name == "covered-mount":
        witness = report["insertion_rejections"][0]
        assert witness["static_check"]["overlaps"] == 0
        assert witness["static_check"]["stands"]
        assert witness["insertion"]["fixed_count"] == len(report["context"])
        assert witness["insertion"]["reason"] in {"blocked", "no-exit"}
        assert not (tmp_path / "models").exists()
    else:
        solution = report["solutions"][0]
        assert solution["patch_area_ldu2"] == 800
        first, second = [addition["insertion"] for addition in solution["additions"]]
        assert first["ok"] and second["ok"]
        assert [first["fixed_count"], second["fixed_count"]] == [1, 2]
        assert 1 in second["joined_to"]
        assert first["offsets_to_seat_ldu"][-1] == second["offsets_to_seat_ldu"][-1] == [0, 0, 0]
        model = out.parent / solution["model"]
        assert model.read_text().count("0 STEP") == 2
