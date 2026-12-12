from collections import Counter

from brickfit.mine import _contained, instances
from brickfit.units import unit_key
from tests.brickfit.test_units import motif


def chain():
    pieces = motif()
    adj = {0: {1, 2}, 1: {0}, 2: {0}}
    return pieces, adj


def test_instances_grow_only_from_frequent():
    pieces, adj = chain()
    pair = {unit_key([pieces[0], pieces[1]]), unit_key([pieces[0], pieces[2]])}
    inst, capped = instances(pieces, adj, [set(), set(), pair], 3)
    assert set(inst[3]) == {frozenset({0, 1, 2})}
    assert not capped
    inst, _ = instances(pieces, adj, [set(), set(), set()], 3)
    assert inst[3] == {}


def test_contained():
    big = Counter({'3001': 10, '3023': 10})
    assert _contained(Counter({'3001': 8, '3023': 1}), big)
    assert not _contained(Counter({'3001': 2, '6141': 8}), big)
