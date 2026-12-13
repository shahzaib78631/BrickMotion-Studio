import numpy as np

from assembly_model.ldraw import load_library
from booklet_mpd.solver.picture import Picture
from booklet_mpd.solver.print_orientation import _body_turns, _coloured_mesh, _rgb_colour, orient_visible_prints
from booklet_mpd.solver.render import View, rasterize


def test_reads_artwork_rotation_on_symmetric_tile():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    library = load_library(str(root / "public/ldraw"))
    part, colour = "98138p2j", 15
    turns = _body_turns(library, part)
    assert len(turns) == 8
    expected = turns[3]
    view = View(yaw=25, pitch=55, scale=4, offset=(64, 64))
    triangles, colours = _coloured_mesh(library, part + ".dat")
    projected = view.project((triangles @ expected.T).reshape(-1, 3)).reshape(-1, 3, 3)
    _, labels = rasterize(projected, np.arange(len(colours)), (128, 128))
    rgb = np.full((128, 128, 3), 210, dtype=np.uint8)
    palette = np.array([_rgb_colour(int(code), colour) for code in colours])
    visible = labels >= 0
    rgb[visible] = palette[labels[visible]]
    picture = Picture.from_rgb(rgb)
    placed, changed = orient_visible_prints(library, [], [(part, colour, np.eye(4))], picture, view)
    assert changed == 1
    np.testing.assert_allclose(placed[0][2][:3, :3], expected, atol=1e-6)
