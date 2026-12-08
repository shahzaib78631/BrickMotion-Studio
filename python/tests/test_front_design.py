from pathlib import Path

import numpy as np

from vehicle_builder.front_design import (
    JOINTS, LANDMARKS, DesignChoice, choice_of, compare_brief, frozen_parts, variant, with_curve_pair,
)
from vehicle_builder.idioms import compile_program
from vehicle_builder.program import parse_program


def test_joint_score_changes_the_preferred_candidate():
    brief = {"name": "flush test", **dict.fromkeys((*LANDMARKS, *JOINTS), 0)}
    candidates = [
        {"number": 0, "geometry": {**brief, "shoulder_rise": 12}},
        {"number": 1, "geometry": {**brief, "hood_height": 4}},
    ]
    result = compare_brief(brief, candidates)
    assert result["independent"]["design"] == 0
    assert result["coupled"]["design"] == 1


def test_numerically_equivalent_landmarks_do_not_break_the_baseline_tie():
    brief = {"name": "tie", **dict.fromkeys((*LANDMARKS, *JOINTS), 0)}
    candidates = [
        {"number": 0, "geometry": {**brief, "hood_height": 4 + 1e-12, "shoulder_rise": 12}},
        {"number": 1, "geometry": {**brief, "hood_height": 4}},
    ]
    result = compare_brief(brief, candidates)
    assert result["independent"]["design"] == 0
    assert result["coupled"]["design"] == 1


def test_variant_leaves_non_front_declarations_unchanged():
    path = Path(__file__).resolve().parents[2] / "samples/vehicle-builder/programs/03_s13_drift_coupe.vprog"
    initial = parse_program(path.read_text())
    requested = DesignChoice(5, "wedge_drop", "curved", "upright_sedan")
    modified = variant(initial, requested)
    assert choice_of(modified) == requested
    assert initial.platform == modified.platform
    assert initial.mudguard == modified.mudguard
    assert initial.wheel_face == modified.wheel_face
    changed = [(a.idiom, a.args.get("zone", a.args.get("end"))) for a, b in zip(initial.calls, modified.calls)
               if a != b]
    assert changed == [("fender_arch", "front"), ("deck", "hood"), ("greenhouse", None)]


def test_frozen_part_check_keeps_chassis_doors_and_rear_immutable():
    piece = "3023.dat", 0, np.eye(3), np.zeros(3)
    parts = [(*piece, (name,)) for name in ("chassis.ldr", "right_door.ldr", "rear_skin.ldr", "hood_skin.ldr",
                                           "fender_front_arch.ldr", "greenhouse_sedan_frame.ldr")]
    assert {key[-1][0] for key in frozen_parts(parts)} == {"chassis.ldr", "right_door.ldr", "rear_skin.ldr"}


def test_learned_curve_pair_replaces_only_front_crowns():
    path = Path(__file__).resolve().parents[2] / "samples/vehicle-builder/programs/03_s13_drift_coupe.vprog"
    root = parse_program(path.read_text())
    original = compile_program(variant(root, DesignChoice(4, "flat_tile", "curved", "canopy_gt")))
    amended = with_curve_pair(original, "11477")
    changed = [(previous, current) for previous, current in zip(original.features, amended.features)
               if previous != current]
    assert len(changed) == 1
    previous, current = changed[0]
    assert previous.name == "fender_front_arch"
    inserted = [piece for piece in current.pieces if piece.part == "11477"]
    assert sorted(piece.position[0] for piece in inserted) == [-70, -50, 50, 70]
