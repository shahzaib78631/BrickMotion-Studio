from pathlib import Path

from vehicle_builder.builder import gates
from vehicle_builder.spec import Brief, Panel, Placement
from vehicle_builder.synthesis import Candidate, combinations, panel_options

import pytest


EXAMPLES = Path(__file__).resolve().parents[2] / "samples/vehicle-builder"


def test_design_compiles_distinct_cabins_and_shared_generated_features():
    coupe = {feature.name for feature in Brief.read(EXAMPLES / "coupe.json").features}
    roadster = {feature.name for feature in Brief.read(EXAMPLES / "roadster.json").features}
    assert {"canopy", "roof_crown", "hood_stripe"} <= coupe - roadster
    assert {"windscreen", "deck_right"} <= roadster - coupe
    assert {"front_intake", "rear_lights", "hood_support", "left_door"} <= coupe & roadster


def test_panel_binds_tile_to_stud_plane():
    class Catalogue:
        def allows(self, part, colour):
            return part in {"3069b", "3070b"} and colour == 0

    panel = Panel("side", (72, -10, -50), (2, 1), 0, "tile",
                  (0, -1, 0, 0, 0, -1, 1, 0, 0))
    first, split = panel_options(panel, Catalogue())
    assert [p.part for p in first.pieces] == ["3069b"]
    assert first.pieces[0].position == (80, -10, -40)
    assert [p.position for p in split.pieces] == [(80, -10, -50), (80, -10, -30)]


def test_search_skips_suffixes_of_failed_placement_prefix():
    choices = [[Candidate(name, (), score, {}) for score in scores]
               for name, scores in (("front", (0, 2)), ("rear", (0, 1)))]
    rejected = set()
    search = combinations(choices, rejected)
    assert next(search)[:2] == (0, (0, 0))
    rejected.add((0,))
    assert [(cost, indices) for cost, indices, _ in search] == [(2, (1, 0)), (3, (1, 1))]


def test_search_combines_features_under_shared_part_limit():
    single = Candidate("front", (Placement("99780", 0, (0, 0, 0)),), 1, {})
    pair = Candidate("front", (Placement("36840", 0, (-10, 0, 0)),
                               Placement("36840", 0, (10, 0, 0))), 2, {})
    candidates = list(combinations([[single, pair], [single, pair]], set(), {"99780": 1}))
    assert [(cost, indices) for cost, indices, _ in candidates] == [(3, (0, 1)), (3, (1, 0)), (4, (1, 1))]


def test_advisory_certificate_cannot_be_overridden_by_car8_verdict():
    log = "\n".join(
        f"{name} hard PASS faults 0 suppressed 0 {summary}"
        for name, summary in (
            ("connected", "1 groups"), ("overlaps", "0 duplicates"), ("pivots", "0 freedoms"),
            ("keepout", "4 volumes"), ("craft", "pass"), ("stability", "pass")
        )
    )
    with pytest.raises(ValueError, match="certify"):
        gates(log + "\ncertify soft FAIL faults 0 suppressed 0 2 of 3 moves certified\nverdict PASS", 4)
