"""global_opt.seated_no_worse: a swap after the fact may not loosen how the step's parts are held."""
import numpy as np

from booklet_mpd.solver.global_opt import seated_no_worse


class FakeCollider:
    """Mates by height: a part at y == 0 is seated on 4 studs, y == -8 rests on one stud, other y floats."""
    native = object()

    def set_model(self, parts):
        self.model = parts

    def mates(self, part, matrix):
        y = float(np.asarray(matrix)[1, 3])
        return ({0.0: 4, -8.0: 1}.get(y, 0), 0.0)


def at(x, y):
    m = np.eye(4)
    m[0, 3], m[1, 3] = x, y
    return ("3710.dat", 84, m)


def test_rejects_layout_held_by_fewer_mates():
    # 40904 step 3: both 1x4 plates seated vs one of them a plate too high on a single stud
    assert not seated_no_worse(FakeCollider(), [], [at(-70, 0), at(70, 0)], [at(-70, 0), at(70, -8)])


def test_rejects_floating_part():
    assert not seated_no_worse(FakeCollider(), [], [at(-70, -8), at(70, -8)], [at(-70, 0), at(70, -40)])


def test_accepts_equally_held_layout():
    assert seated_no_worse(FakeCollider(), [], [at(-70, 0), at(70, 0)], [at(-70, 0), at(-30, 0)])


def test_accepts_better_held_layout():
    assert seated_no_worse(FakeCollider(), [], [at(-70, 0), at(70, -8)], [at(-70, 0), at(70, 0)])


def test_no_native_collider_does_not_block():
    class NoNative:
        native = None
    assert seated_no_worse(NoNative(), [], [at(0, 0)], [at(0, -40)])
    assert seated_no_worse(None, [], [at(0, 0)], [at(0, -40)])
