from pathlib import Path

from brickfit.e0 import count_pieces, pick

MPD = """0 FILE main.ldr
1 4 0 0 0 1 0 0 0 1 0 0 0 1 sub.ldr
1 4 0 24 0 1 0 0 0 1 0 0 0 1 sub.ldr
1 15 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat
0 NOFILE
0 FILE sub.ldr
1 1 0 0 0 1 0 0 0 1 0 0 0 1 3023.dat
1 1 0 8 0 1 0 0 0 1 0 0 0 1 3024.dat
1 1 0 16 0 1 0 0 0 1 0 0 0 1 54200.dat
0 NOFILE
"""


def test_count_pieces_expands_submodels(tmp_path: Path):
    p = tmp_path / 'm.mpd'
    p.write_text(MPD)
    assert count_pieces(p) == 7


def test_count_pieces_plain_ldr(tmp_path: Path):
    p = tmp_path / 'm.ldr'
    p.write_text('0 x\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 3002.dat\n')
    assert count_pieces(p) == 2


def test_pick_is_seeded_and_tolerates_small_bands():
    sizes = {Path(f'm{i}'): i for i in range(10, 60)}
    a = pick(sizes, [(10, 20), (20, 40), (100, 120)], per_band=3, seed=7)
    b = pick(sizes, [(10, 20), (20, 40), (100, 120)], per_band=3, seed=7)
    assert a == b
    assert len(a['10-20']) == 3 and all(10 <= sizes[p] < 20 for p in a['10-20'])
    assert a['100-120'] == []
