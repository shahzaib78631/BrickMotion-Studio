"""The foreground area in LDU^2 must not depend on the resolution the picture is stored at."""
import cv2
import numpy as np

from booklet_mpd.solver.pipeline import _fg_area_ldu2


def test_area_same_at_double_resolution():
    rgb = np.full((300, 400, 3), (212, 236, 252), np.uint8)
    cv2.rectangle(rgb, (100, 80), (300, 220), (150, 60, 30), -1)
    cv2.rectangle(rgb, (100, 80), (300, 220), (0, 0, 0), 2)
    fine = cv2.resize(rgb, (800, 600), interpolation=cv2.INTER_NEAREST)
    a, b = _fg_area_ldu2(rgb, 0.479), _fg_area_ldu2(fine, 0.479 / 2)
    assert a > 0 and abs(b - a) / a < 0.08
