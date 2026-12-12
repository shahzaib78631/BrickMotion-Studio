"""Regression tests for exterior fitting and two-sided hidden support search."""

from contextlib import closing

import numpy as np
import pytest

from brickgen.region_search import (
    LIBRARY, BrickGenNative, ForgeClient, LDrawLibrary, Mount, Placement, Region, TargetView, connect_mounts,
    enumerate_ground, generated_moves, infer_hosts, load_world, mount_options, release_candidates, replay_pieces,
    view_axes, visible_release,
)


def test_region_score_ignores_occluded_geometry_and_requires_depth():
    mask = np.array([[True, True, False]])
    target = TargetView("left", view_axes("left"), np.zeros(2), 1, mask, np.array([[4, 4, 0]]))
    region = Region(target, np.array([[12, 12, 7]]))
    assert region.score(np.array([[4, 4, 10]])) == 1
    assert region.score(np.array([[4, 4, 1]])) == pytest.approx(2 / 3)
    assert region.score(np.array([[8, 8, 10]])) < 0.25


def test_two_sided_search_derives_both_bracket_locations():
    if not (LIBRARY / "parts/36841.dat").exists():
        pytest.skip("Requires the workspace LDraw library")
    chassis = Placement("3031", np.array([[0, 0, 1, -200], [0, 1, 0, -64], [-1, 0, 0, 0], [0, 0, 0, 1]]), 0)
    carrier = Placement("3710", np.array([[0, 1, 0, -252], [0, 0, -1, -46], [-1, 0, 0, 0], [0, 0, 0, 1]]), 0)
    shape = (20, 80)
    target = TargetView("left", view_axes("left"), np.array([-39.5, -55.5]), 1, np.ones(shape, dtype=bool),
                        np.full(shape, -260.0))
    region = Region(target, np.full(shape, np.inf))
    with closing(BrickGenNative(use_studio=False)) as engine:
        load_world(engine, [chassis])
        hosts = infer_hosts(engine, region)
        assert hosts == [0]
        grounded = enumerate_ground(engine, hosts, ["36841"], region, 0)
        assert not engine.hits(carrier.part, carrier.matrix)
        carrier_id = engine.add(carrier.part, carrier.color, carrier.matrix)
        bridges = mount_options(engine, carrier_id, ["36841"], grounded, 0)
        translations = {tuple(np.rint(bridge.matrix[:3, 3])) for bridge, host in bridges if host == 0}
        assert {(-230, -56, -30), (-230, -56, 30)} <= translations


def test_full_replay_reports_trapped_generated_part_and_handles_groups():
    plan = {"complete": True, "moves": [
        {"certified": True, "pieces": ["0:4", "0:6"], "parts": ["3031.dat", "36841.dat"], "flag": "none"},
        {"certified": False, "pieces": ["0:5"], "parts": ["36841.dat"], "flag": "no-exit"},
        {"certified": False, "pieces": ["0:2"], "parts": ["5091.dat"], "flag": "unjoined"},
    ]}
    failed = generated_moves(plan, 5, 2)
    assert failed["parts_certified"] == 1
    assert not failed["complete"]
    assert failed["failures"][0]["flag"] == "no-exit"
    plan["moves"][1]["certified"] = True
    assert generated_moves(plan, 5, 2)["complete"]


def test_two_piece_mount_spans_gap_and_rejects_unmated_pose():
    if not (LIBRARY / "parts/3024.dat").exists():
        pytest.skip("Requires the workspace LDraw library")

    def plate(y, x=0):
        pose = np.eye(4)
        pose[:3, 3] = [x, y, 0]
        return Placement("3024", pose, 0)

    with closing(BrickGenNative(use_studio=False)) as engine, ForgeClient() as forge:
        load_world(engine, [plate(0), plate(-24)])
        ground = [Mount((plate(-8),), 0)]
        options, metrics = connect_mounts(engine, forge, ground, [plate(-16), plate(-16, 2)])
        assert metrics["valid_chains"] == len(options) == 1
        assert options[0].pieces[-1].pose_key() == plate(-16).pose_key()
        assert engine.size() == 2
        assert replay_pieces(engine, list(options[0].pieces))
        assert engine.check().groups == 1


def test_hidden_repair_combines_related_witnesses_without_global_edits():
    interface = {"blocked_interfaces": [
        {"indices": [2, 9], "sampled_poses": 14},
        {"indices": [4, 9], "sampled_poses": 11},
        {"indices": [9], "sampled_poses": 4},
        {"indices": [7], "sampled_poses": 2},
    ]}
    assert release_candidates([interface], limit=1) == [[2, 4, 9]]


def test_released_piece_is_rejected_if_its_silhouette_is_exposed():
    if not (LIBRARY / "parts/3024.dat").exists():
        pytest.skip("Requires the workspace LDraw library")
    pose = np.eye(4)
    shifted = pose.copy()
    shifted[0, 3] = 24
    lib = LDrawLibrary(str(LIBRARY))
    context = [Placement("3024", pose, 0)]
    removed = [Placement("3024", shifted, 0)]
    assert visible_release(lib, context, removed, [])["top"] > 0
