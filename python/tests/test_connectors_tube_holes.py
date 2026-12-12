"""Catalogue parts with a 2x2-style centre tube and studs but no stud holes underneath (BrickNet labels
leave them out for e.g. 65700, the round plate with melting drops): the tube grips the four studs around
it, so they sit on studs like any plate."""
import numpy as np

from brickheadz.connectors import catalog


def _holes(part):
    return sorted(tuple(np.round(c.frame[:3, 3], 1)) for c in catalog().connectors(part) if c.sub == "hole")


def test_plate_with_centre_tube_gets_holes_under_its_studs():
    assert _holes("65700.dat") == [(-10.0, 8.0, -10.0), (-10.0, 8.0, 10.0), (10.0, 8.0, -10.0), (10.0, 8.0, 10.0)]


def test_tube_not_one_plate_or_brick_down_is_left_alone():
    assert _holes("24947.dat") == []     # inverted dome: the tube is at its tip
    assert _holes("49309.dat") == []     # inverted cone


def test_parts_with_holes_are_unchanged():
    assert len(_holes("3022.dat")) == 4
    assert len(_holes("3062a.dat")) == 0  # 1x1 round brick: its tube takes the stud on its own axis
