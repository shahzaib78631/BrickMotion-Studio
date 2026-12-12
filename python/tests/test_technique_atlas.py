from contextlib import closing
import json
import sqlite3
import zlib

import numpy as np
import pytest

from brickgen.native import BrickGenNative
from brickgen.part_search import target_from_mesh
from brickgen.region_search import Placement
from brickgen.technique_atlas import SCHEMA, TechniqueAtlas, connected_patch, patches
from brickgen.technique_compose import graft, slope_profile, sloped_finish
from brickgen.technique_metadata import MODEL_SCHEMA, ModelEvidence, save_model


def test_miner_preserves_joints_and_learns_external_anchors():
    graph = [{1}, {0, 2}, {1, 3}, {2, 4}, {3, 5}, {4}, set()]
    assert connected_patch(0, graph, np.arange(7), 5, np.ones(7, dtype=bool)) == list(range(5))
    poses = [np.eye(4) for _ in graph]
    for i, pose in enumerate(poses):
        pose[:3, 3] = [i * 20, 0, 0]
    pieces = [{"part": ("54200" if i == 0 else "3024") + ".dat", "bbox": [i * 20, 0, 0, i * 20 + 20, 8, 20],
               "matrix": pose.ravel(), "color": 0, "path": ["roof.ldr"] if i == 0 else [], "step": i}
              for i, pose in enumerate(poses)]
    examples = list(patches({"pieces": pieces, "edges": [(i, j) for i, row in enumerate(graph) for j in row if i < j]},
                            {"54200": ("Slope", ("slope",))}, True))
    assert examples
    assert all(len(example[3]["pieces"]) == len(example[3]["joints"]) + 1 for example in examples)
    assert {"roof", "slope"} <= examples[0][1]
    assert examples[0][3]["anchors"][0][0] == "3024"


def test_miner_records_every_boundary_placement():
    pieces = [{"part": "54200.dat" if i == 0 else "3024.dat", "matrix": np.eye(4).ravel(),
               "bbox": [i * 4, 0, 0, i * 4 + 20, 8, 20], "color": 0, "step": i, "path": []}
              for i in range(12)]
    data = {"pieces": pieces, "edges": [(0, i) for i in range(1, len(pieces))]}
    _, _, _, first = next(patches(data, {"54200": ("Slope", ("cheese-slope",))}, False))
    assert first["source_placement_indices"] == list(range(5))
    assert first["source_anchor_indices"] == list(range(5, 12))
    assert [anchor[3] for anchor in first["anchors"]] == [[0]] * 7


def test_catalog_queries_require_the_same_carrier_member_and_role(tmp_path):
    carrier = np.eye(4)
    carrier[:3, 3] = [10, 20, 30]
    relative = np.array([[0, -1, 0, 5], [0, 0, -1, 7], [1, 0, 0, 11], [0, 0, 0, 1]])
    data = {"pieces": [{"part": part, "matrix": pose.ravel().tolist()}
                       for part, pose in (("99781.dat", carrier), ("2412b.dat", carrier @ relative),
                                          ("54200.dat", np.eye(4)))],
            "edges": [[0, 1, 1, 4], [0, 2, 1, 4], [1, 2, 1, 4]],
            "edge_details": [{"kind": "fixed", "contacts": []}] * 3, "groups": 1, "submodels": []}
    path = tmp_path / "atlas.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA + MODEL_SCHEMA)
        model = save_model(db, "MOC/sample.ldr", "moc", True, ModelEvidence(data))
        payload = {"source_model_id": model, "source_placement_indices": [1, 2],
                   "source_anchor_indices": [0], "anchors": [["99781", 16, [], [0, 1]]], "joints": [[0, 1]]}
        db.execute("INSERT INTO motifs VALUES (1,'signature','moc','MOC/sample.ldr',2,10,10,10,2,?)",
                   (zlib.compress(json.dumps(payload).encode()),))
        db.execute("INSERT INTO tags VALUES ('slotted-grille',1)")
        db.executemany("INSERT INTO motif_interfaces VALUES (1,'99781',?,?,'fixed','boundary')",
                       [("2412b", "sideways-mount"), ("54200", "aligned")])
        db.execute("INSERT INTO motif_interfaces VALUES (1,'2412b','54200','sideways-mount','fixed','internal')")
        db.commit()
    with closing(TechniqueAtlas(path)) as atlas:
        assert not atlas.examples("slotted-grille", part="54200", carrier="99781", role="sideways-mount")
        assert not atlas.examples("slotted-grille", part="2412b", carrier="99781", location="internal")
        assert atlas.examples("slotted-grille", part="54200", carrier="2412b", location="internal")
        [match] = atlas.examples("slotted-grille", part="2412b", carrier="99781", role="sideways-mount",
                                 location="boundary", details=True)
        sideways = match["boundary_interfaces"][0]
        assert sideways["up_axis_angle_degrees"] == 90
        np.testing.assert_allclose(sideways["member_in_carrier_frame"], relative, atol=1e-12)
        np.testing.assert_array_equal(sideways["member_in_model_frame"], carrier @ relative)
        assert "direction-change-carrier" in sideways["inferred_tags"]
        assert [link["native_edge"] for link in match["internal_interfaces"]] == [[1, 2], [1, 2]]
        [usage] = atlas.interfaces("99781", "2412b", "direction-change-carrier", "fixed")
        assert usage["example"] == sideways
        assert atlas.interfaces("2412b", "99781", "direction-change-carrier", "fixed") == []


def test_native_detail_reports_contact_for_exact_piece_pair(tmp_path):
    model = tmp_path / "stack.ldr"
    model.write_text("0 Two stacked plates\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3024.dat\n"
                     "1 4 0 -8 0 1 0 0 0 1 0 0 0 1 3024.dat\n")
    with closing(BrickGenNative(use_studio=False, with_metadata=True)) as engine:
        standard = engine.load_model(model)
        detailed = engine.load_model(model, detailed=True)
    assert standard["edges"] == detailed["edges"]
    [edge] = detailed["edges"]
    [joint] = detailed["edge_details"]
    assert edge[:2] == [0, 1]
    assert edge[2] > 0
    assert joint["kind"] == "revolute"
    assert joint["source"] == "connectors"
    assert len(joint["contacts"]) == edge[2]
    assert all(piece["has_connectors"] for piece in detailed["pieces"])


def test_graft_uses_the_boundary_frame_without_scaling():
    anchor = ["3024", 0, [[1, 0, 0, 20], [0, 1, 0, 0], [0, 0, 1, 0]], [0]]
    motif = {"pieces": [["54200", 0, [[1, 0, 0, 20], [0, 1, 0, -8], [0, 0, 1, 0]]]]}
    rotation = np.array([[0, -1, 0, 10], [1, 0, 0, 20], [0, 0, 1, 30], [0, 0, 0, 1]])
    attached = graft(motif, anchor, Placement("3024", rotation, 14))
    assert attached[0].matrix[:3, 3].tolist() == [18, 20, 30]
    assert np.array_equal(attached[0].matrix[:3, :3], rotation[:3, :3])


def test_surface_alignment_rejects_steps_under_the_same_roof_footprint():
    def quad(a, b, ya, yb):
        return [[[0, ya, a], [40, ya, a], [0, yb, b]], [[40, ya, a], [40, yb, b], [0, yb, b]]]

    smooth = np.array(quad(0, 40, 40, 0), dtype=float)
    stairs = np.array(quad(0, 20, 30, 30) + quad(20, 40, 10, 10), dtype=float)
    target = target_from_mesh(smooth, "top", 2)
    profile = slope_profile(target)
    assert profile is not None
    assert sloped_finish(smooth, target, profile) == pytest.approx(1.0)
    assert sloped_finish(stairs, target, profile) == 0.0
