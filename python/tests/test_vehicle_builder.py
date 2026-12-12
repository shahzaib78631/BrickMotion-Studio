from pathlib import Path

from vehicle_builder.benchmark_10mocs import PROGRAMS_DIR, reuse_audit
from vehicle_builder.builder import _witness_nogood, gates
from vehicle_builder.idioms import compile_program, mirror_placement
from vehicle_builder.program import ProgramError, parse_program
from vehicle_builder.spec import (
    Brief, ChoiceFeature, ChoiceOption, IDENTITY, Panel, Placement,
)
from vehicle_builder.synthesis import Candidate, combinations, panel_options, propose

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


def test_vprog_enforces_symmetry_block_for_lateral_idioms():
    bad = """
vehicle "Bad Sym" (platform=speed_champ):
    palette(primary=4, trim=0, structure=72, interior=0, glass=40, head_lens=47, tail_lens=36)
    fender_arch(end=front, profile=curved)
"""
    with pytest.raises(ProgramError, match="symmetry error"):
        parse_program(bad, source="bad.vprog")


def test_vprog_reports_unknown_idiom_with_suggestion():
    bad = """
vehicle "Bad Idiom" (platform=speed_champ):
    palette(primary=4, trim=0, structure=72, interior=0, glass=40, head_lens=47, tail_lens=36)
    facia(end=front, tier=low, pattern=full_bar)
"""
    with pytest.raises(ProgramError, match="did you mean fascia"):
        parse_program(bad, source="bad.vprog")


def test_vprog_expands_repeat_loop_and_mirror_exceptions():
    prog = """
vehicle "Loop Car" (platform=speed_champ):
    palette(primary=4, secondary=71, trim=0, structure=72, interior=0, glass=40, head_lens=47, tail_lens=36)
    with mirror(plane=x=0, exceptions=[steering_wheel]):
        fender_arch(end=front, profile=boxy_flare)
    repeat(n=3, var=i):
        surface_rib(zone=bed, z=70 + i * 20, width=4, style=grille, colour=trim)
"""
    vp = parse_program(prog, source="loop.vprog")
    ribs = [c for c in vp.calls if c.idiom == "surface_rib"]
    assert [r.args["z"] for r in ribs] == [70, 90, 110]
    assert vp.mirror_blocks == 1
    assert vp.repeat_blocks == 1
    assert vp.symmetry_exceptions == ("steering_wheel",)


def test_mirror_placement_swaps_handed_twins_with_catalog_plane():
    # 5091 and 5092 are handed twins whose local mirror plane is Z in catalog.json
    right = Placement("5091", 4, (60, 0, -190), IDENTITY)
    left = mirror_placement(right)
    assert left is not None
    assert left.part == "5092"
    assert left.position == (-60, 0, -190)
    assert left.rotation == (-1, 0, 0, 0, 1, 0, 0, 0, -1)


def test_large_panel_uses_fast_strip_cover():
    class Catalogue:
        def allows(self, part, colour):
            return part in {"3032", "3795", "3020", "3022", "3023", "3024"}

    panel = Panel("wagon_roof", (-50, -64, 10), (6, 8), 72, "plate", IDENTITY)
    options = panel_options(panel, Catalogue())
    assert options
    # Optimal cover of 6x8 with 6x4 plates (3032) is just 2 plates!
    assert options[0].cost == 2


def test_choice_feature_and_assembly_nogood_pruning():
    class Catalogue:
        def allows(self, part, colour):
            return part != "5091"

    feat = ChoiceFeature(
        "tip",
        (
            ChoiceOption("wedge", (Placement("5091", 85, (0, 0, 0)),), 0),
            ChoiceOption("tile", (Placement("3069b", 85, (0, 0, 0)),), 1),
        ),
    )
    opts = propose(feat, Catalogue())
    assert len(opts) == 1 and opts[0].metrics["choice"] == "tile"

    # Verify nogood pruning skips blocking dash+beltline assignment
    c0 = [Candidate("dash", (Placement("3666", 0, (0, 0, 0)),), 0, {}),
          Candidate("dash", (Placement("3710", 0, (0, 0, 0)),), 1, {})]
    c1 = [Candidate("belt", (Placement("36841", 0, (0, 0, 0)),), 0, {}),
          Candidate("belt", (Placement("3023", 0, (0, 0, 0)),), 2, {})]
    ng = _witness_nogood(
        {"witness": [{"parts": ["36841.dat"], "blocker": "3666.dat"}]},
        (c0[0], c1[0]),
        (0, 0),
        [c0, c1],
    )
    assert ng == {0: 0, 1: 0}
    remaining = [(cost, idx) for cost, idx, _ in combinations([c0, c1], set(), rejected_nogoods=[ng])]
    assert (0, (0, 0)) not in remaining
    assert remaining[0] == (1, (1, 0))


def test_all_ten_vprog_programs_parse_compile_and_pass_reuse_audit():
    files = sorted(PROGRAMS_DIR.glob("*.vprog"))
    assert len(files) == 10
    programs = [parse_program(p.read_text(), source=p.name) for p in files]
    for p, vp in zip(files, programs):
        brief = compile_program(vp)
        assert brief.name == vp.name
        assert len(brief.features) >= 15
    audit = reuse_audit(programs)
    assert audit["idiom_reuse_ratio_ge3"] >= 0.75
    assert audit["option_reuse_ratio_ge2"] >= 0.70
