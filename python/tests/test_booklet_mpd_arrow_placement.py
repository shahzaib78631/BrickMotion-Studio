import cv2
import numpy as np
from pathlib import Path

from assembly_model.ldraw import load_library
from booklet_mpd.solver.arrow_placement import Arrow, contact_arrow_support, propose_arrow_lifts
from booklet_mpd.solver.picture import Picture
from booklet_mpd.solver.render import View

LIBRARY = load_library(str(Path(__file__).resolve().parents[2] / "public/ldraw"))


def test_directed_arrows_recover_heads_without_using_red_brick_as_an_arrow():
    rgb = np.full((120, 120, 3), 255, dtype=np.uint8)
    red = (220, 3, 3)
    cv2.line(rgb, (30, 14), (30, 49), red, 2)
    cv2.fillConvexPoly(rgb, np.array([[24, 45], [36, 45], [30, 67]], dtype=np.int32), red)
    cv2.rectangle(rgb, (75, 38), (104, 65), (15, 15, 15), -1)
    cv2.rectangle(rgb, (77, 40), (102, 63), red, -1)
    arrows = Picture.from_rgb(rgb).directed_arrows
    assert len(arrows) == 1
    assert np.linalg.norm(arrows[0].tip - [30, 67]) < 3
    assert arrows[0].direction[1] > 0.99


def test_stud_arrow_proposes_a_drawn_lift_and_rejects_the_adjacent_seat():
    view = View(yaw=0, pitch=0)
    seat = np.eye(4)
    seat[:3, 3] = [80, 60, 0]
    wrong = seat.copy()
    wrong[0, 3] += 20
    # Two different anti-studs on the 1x4 brick form one arrow pair.
    arrows = tuple(Arrow(np.array([x, 30]), np.array([x, 80]), np.array([0, 1])) for x in (50, 110))
    lifts = propose_arrow_lifts(LIBRARY, view, "3010", seat[:3, :3], np.stack((seat[:3, 3], wrong[:3, 3])), arrows, 152)
    assert len(lifts) == 2  # The wrong seat can explain only one of the two arrows.
    assert lifts[0][0] == 0
    assert lifts[0][1] == 54
    np.testing.assert_array_equal(lifts[0][2], [0, -54, 0])
    floated = seat.copy()
    floated[:3, 3] += lifts[0][2]
    wrong_floated = wrong.copy()
    wrong_floated[:3, 3] += lifts[0][2]
    assert contact_arrow_support(LIBRARY, view, [("3010", 15, seat)], [("3010", 15, floated)], arrows) > 0.99
    assert contact_arrow_support(LIBRARY, view, [("3010", 15, wrong)], [("3010", 15, wrong_floated)], arrows) < 0.51
    assert contact_arrow_support(LIBRARY, view, [("3010", 15, floated)], [("3010", 15, seat)], arrows) == 0


def test_unknown_stud_metadata_leaves_other_placement_paths_available():
    arrow = Arrow(np.array([10, 10]), np.array([10, 30]), np.array([0, 1]))
    assert propose_arrow_lifts(LIBRARY, View(), "part-without-connector-metadata", np.eye(3), np.zeros((1, 3)), (arrow,), 152) == []
