import numpy as np

from brickfit.ldraw import Piece, norm_name, read_model, sym_group
from brickfit.units import unit_key


def ry(deg):
    a = np.radians(deg)
    return np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])


def rx(deg):
    a = np.radians(deg)
    return np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])


def motif(R=np.eye(3), t=np.zeros(3), round_yaw=0.0, jitter=0.0, shift=0.0):
    """2x2 plate, a 1x1 round plate on one stud, a 45 slope on the other side."""
    rng = np.random.default_rng(1)
    local = [('3022', np.eye(3), np.array([0, 0, 0.0])),
             ('6141', ry(round_yaw), np.array([-10 + shift, -8, -10.0])),
             ('3040', np.eye(3), np.array([0, -24, 10.0]))]
    return [Piece(p, R @ r, R @ (x + jitter * rng.standard_normal(3)) + t) for p, r, x in local]


def test_norm_name():
    assert norm_name('3023b.dat') == '3023'
    assert norm_name('3069bp01.dat') == '3069bp01'
    assert norm_name('parts\\3001.DAT') == '3001'


def test_sym_groups():
    assert len(sym_group('6141')) >= 4
    assert len(sym_group('3020')) == 2
    assert len(sym_group('3040')) == 1


def test_key_frame_free_and_order_free():
    k = unit_key(motif())
    assert unit_key(motif(R=ry(90) @ rx(180), t=np.array([120, -48, 37.0]))) == k
    assert unit_key(list(reversed(motif()))) == k


def test_key_folds_part_symmetry():
    assert unit_key(motif(round_yaw=90)) == unit_key(motif())


def test_key_sees_real_changes_and_tolerates_jitter():
    k = unit_key(motif())
    assert unit_key(motif(shift=20)) != k
    assert unit_key(motif(jitter=0.1)) == k


def test_read_model_composes_submodels(tmp_path):
    p = tmp_path / 'm.mpd'
    p.write_text('0 FILE main.ldr\n1 4 100 0 0 0 0 1 0 1 0 -1 0 0 sub.ldr\n0 FILE sub.ldr\n'
                 '1 16 20 0 0 1 0 0 0 1 0 0 0 1 3023b.dat\n')
    (pc,) = read_model(p)
    assert pc.part == '3023' and pc.colour == 4
    assert np.allclose(pc.t, [100, 0, -20])
