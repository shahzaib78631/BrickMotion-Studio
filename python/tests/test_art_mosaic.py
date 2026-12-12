from collections import Counter
from pathlib import Path

import pytest

from booklet_mpd.art_mosaic import reconstruct


@pytest.mark.parametrize(("set_id", "booklet", "variants", "part"), [
    ("31199", "6332227", "ABC", "6141"),
    ("31197", "6332214", "ABCD", "98138"),
])
def test_art_booklet_exports_all_numbered_panels(set_id, booklet, variants, part):
    root = Path(__file__).resolve().parents[2]
    pdf = root / ".cache/instructions/omr-catalog/pdf" / f"{set_id}-{booklet}.pdf"
    if not pdf.exists():
        pytest.skip("Official booklet is absent from the local corpus")
    number, models, metrics = reconstruct(pdf)
    assert number == set_id
    assert list(models) == list(variants)
    assert sum(row["glyphs"] for row in metrics) == 2296 * len(variants)
    for model in models.values():
        entries = [line.split() for line in model.splitlines() if line.startswith("1 ")]
        counts = Counter(row[-1] for row in entries)
        assert len(entries) == 2488
        assert counts["65803.dat"] == 9
        assert counts["2780.dat"] == 40
        face = [row for row in entries if row[-1] == f"{part}.dat"]
        assert {(int(row[2]), int(row[3]), int(row[4])) for row in face} == {
            (x, -8, z) for x in range(-470, 471, 20) for z in range(-470, 471, 20)
        }
        assert len(face) == 2304
