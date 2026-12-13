from pathlib import Path

import numpy as np

from assembly_model.ldraw import load_library
from booklet_mpd.solver.threaded_parts import threaded_candidates


def test_ring_can_thread_an_eyelet_but_not_a_capped_stud_hole():
    library = load_library(str(Path(__file__).resolve().parents[2] / "public/ldraw"))
    eyelet = [("11458", 0, np.eye(4))]
    placements = threaded_candidates(library, "73767", eyelet)
    assert placements
    assert all(p["kind"] == "threaded" and p["host"] == 0 for p in placements)
    assert all(np.isclose(np.linalg.det(p["matrix"][:3, :3]), 1.0) for p in placements)
    assert threaded_candidates(library, "73767", [("3023", 0, np.eye(4))]) == []
    assert threaded_candidates(library, "3023", eyelet) == []
