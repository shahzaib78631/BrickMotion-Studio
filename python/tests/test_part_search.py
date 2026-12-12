"""Regression tests for projected geometry and learned attachment evidence."""

import json
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from brickgen.part_knowledge import SCHEMA, UsageModel, model_rows
from brickgen.part_search import (
    LIBRARY, BrickGenNative, LDrawLibrary, TargetView, catalogue_candidates, mesh, score_surface, search,
    target_from_mesh,
)


def test_surface_ranking_accounts_for_depth_and_crop():
    surface = np.array([[[-6, -6, 3], [6, -6, 3], [6, 6, 3]], [[-6, -6, 3], [6, 6, 3], [-6, 6, 3]]])
    view = target_from_mesh(surface, "front")
    assert score_surface(surface, view) == pytest.approx(1)
    assert score_surface(surface + [0, 0, 4], view) < 0.9
    assert score_surface(surface * [4, 1, 1], view) < 0.6
    assert score_surface(surface + [30, 0, 0], view) == 0


def test_query_rejects_empty_and_invalid_masks():
    item = {"view": "front", "origin": [0, 0], "cell": 2}
    with pytest.raises(ValueError, match="no occupied"):
        TargetView.from_json({**item, "mask": ["..."]})
    with pytest.raises(ValueError, match="rectangular"):
        TargetView.from_json({**item, "mask": ["###", ".."]})


def test_catalogue_considers_mating_geometry_and_skips_decorated_variants(tmp_path):
    catalog = tmp_path / "catalog.npz"
    np.savez(catalog, names=["alias", "obstruction", "fork"], bounds=[[0, 0, 0, 4, 12, 36]] * 3,
             connectors=[1, 0, 1], variants=[True, False, False])
    assert catalogue_candidates(catalog, [12, 4, 36], 2) == ["fork"]


def test_learned_part_rows_preserve_direction_and_relative_transform(tmp_path):
    host = np.eye(4)
    child = np.array([[0, -1, 0, 8], [1, 0, 0, 4], [0, 0, 1, 0], [0, 0, 0, 1]])
    data = {"pieces": [{"part": "4070.dat", "color": 0, "matrix": host.ravel()},
                       {"part": "3024.dat", "color": 47, "matrix": child.ravel()}],
            "edges": [[0, 1, 1, 4]]}
    counts, mates = model_rows(data)
    assert counts["3024", 47] == 1
    assert mates["4070", "3024", "sideways"][0] == 1
    assert json.loads(mates["4070", "3024", "sideways"][1]) == child[:3].tolist()
    database = tmp_path / "knowledge.sqlite"
    with sqlite3.connect(database) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO frequency VALUES ('cars','3024',12,6)")
        db.execute("INSERT INTO partner VALUES ('cars','4070','3024','sideways',6,4)")
    model = UsageModel(database, "cars")
    try:
        assert model.boost("4070", "3024", "sideways") > model.boost("4070", "3024", "aligned")
        assert model.boost("unseen-host", "3024", "sideways") == 0
    finally:
        model.close()


def test_fork_surface_search_requires_a_native_mate():
    if not (LIBRARY / "parts/79741.dat").exists():
        pytest.skip("Requires the workspace LDraw library")
    with closing(BrickGenNative(use_studio=False)) as engine:
        lib = LDrawLibrary(str(LIBRARY))
        clip = {"part": "15712", "color": 0, "matrix": np.eye(4).tolist()}
        engine.add("15712", 0, np.eye(4))
        pose = engine.candidates("79741", [0])["matrices"][0]
        geometry = mesh(lib, "79741") @ pose[:3, :3].T + pose[:3, 3]
        views = [target_from_mesh(geometry, view, 0.75) for view in ("front", "left", "top")]
        options = search(engine, lib, [clip], [0], views, ["34173", "79741", "3001"])
        assert options[0]["part"] == "79741"
        assert options[0]["geometry_score"] == pytest.approx(1)
        assert options[0]["mates"] >= 1
        assert engine.size() == 0
