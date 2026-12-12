"""Arrow and new-part-outline checks added for 40904 step 4 (booklet_mpd.solver.exact_place / scorer)."""
import numpy as np

from booklet_mpd.solver import exact_place as EP
from booklet_mpd.solver.scorer import outline_regions, red_outline_mask


class _View:
    """Orthographic view looking down -z: image u = x, v = y (LDraw y is down, as in the image)."""
    matrix = np.eye(3)
    offset = (0.0, 0.0)
    scale = 1.0


def test_misaligned_only_when_move_runs_across_the_arrows(monkeypatch):
    monkeypatch.setattr(EP, "ARROW_ALIGN", 0.9)
    vertical = [(np.array([0.0, 1.0]), 17.0)]
    assert not EP._misaligned(_View, np.array([0.0, 1.0, 0.0]), 1.0, vertical)
    assert EP._misaligned(_View, np.array([1.0, 0.0, 0.0]), 1.0, vertical)
    assert not EP._misaligned(_View, np.array([0.0, 0.0, 1.0]), 1.0, vertical)   # along the line of sight
    assert not EP._misaligned(_View, np.array([1.0, 0.0, 0.0]), 1.0, [])          # no arrows: no check


def test_blue_outline_detected_and_enclosed_region_filled():
    rgb = np.full((60, 60, 3), (211, 237, 252), np.uint8)
    rgb[10:40, 10] = rgb[10:40, 40] = (10, 157, 220)
    rgb[10, 10:41] = rgb[39, 10:41] = (10, 157, 220)
    mask = red_outline_mask(rgb, np.zeros((60, 60), bool))
    assert mask[10, 20] and mask[25, 10]
    regions = outline_regions(mask)
    assert len(regions) == 1 and regions[0][25, 25] and not regions[0][50, 50]


def test_solid_blue_face_is_not_an_outline():
    rgb = np.full((60, 60, 3), (211, 237, 252), np.uint8)
    rgb[10:40, 10:40] = (10, 157, 220)
    assert not red_outline_mask(rgb, np.zeros((60, 60), bool))[20:30, 20:30].any()
