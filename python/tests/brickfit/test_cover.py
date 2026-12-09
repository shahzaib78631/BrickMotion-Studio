import numpy as np

from brickfit.cover import Matcher, tile
from brickfit.ldraw import Piece
from brickfit.units import template, unit_key
from tests.brickfit.test_units import motif, rx, ry


def unit(pieces, support=30):
    return {'key': unit_key(pieces), 'size': len(pieces), 'support': support, 'template': template(pieces)}


def test_matcher_finds_moved_turned_copies():
    u = unit(motif())
    scene = motif(R=ry(90) @ rx(180), t=np.array([200, -40, 60.0]), round_yaw=90) + motif(t=np.array([400, 0, 0.0]))
    found = Matcher([u]).find(scene)
    assert {s for _, s in found} == {frozenset({0, 1, 2}), frozenset({3, 4, 5})}


def test_matcher_rejects_wrong_offset():
    u = unit(motif())
    assert Matcher([u]).find(motif(shift=20)) == []


def test_tile_never_overlaps_and_prefers_large():
    m = motif()
    big, small = unit(m), unit(m[:2], support=999)
    inst = Matcher([big, small]).find(m)
    tiles = tile(inst, {big['key']: big, small['key']: small})
    assert [len(s) for _, s in tiles] == [3]
