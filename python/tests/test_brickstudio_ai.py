import csv
import json

import pytest

from brickstudio_ai.language import prompt_constraints


def test_prompt_pins_design_roles():
    assert prompt_constraints(
        "16-stud arched storefront with dark red walls, tan trim and a dark green awning"
    ) == {
        "width": 16, "feature": "arched", "storefront": "awning",
        "wall_color": 320, "trim_color": 19, "accent_color": 288,
    }
    assert prompt_constraints("shop without an awning") == {"storefront": "plain"}
    with pytest.raises(ValueError, match="Unsupported width"):
        prompt_constraints("14-stud storefront")


def test_checkpoint_completion_keeps_frozen_fields():
    torch = pytest.importorskip("torch")
    from brickstudio_ai.__main__ import CHECKPOINT
    from brickstudio_ai.language import FIELDS
    from brickstudio_ai.model import load_model, sample

    torch.set_num_threads(2)
    model = load_model(CHECKPOINT)
    pinned = {"feature": "arched", "wall_color": 320}
    program = sample(model, pinned, seed=31)
    assert set(program) == set(FIELDS)
    assert all(program[key] == value for key, value in pinned.items())
    assert sample(model, pinned, seed=31) == program


def test_corpus_rejects_shared_holdout_groups(tmp_path):
    pytest.importorskip("torch")
    from brickstudio_ai.training import read_corpus

    path = tmp_path / "unsafe.jsonl"
    rows = [
        {"source": source, "group": "shared", "split": split, "program": {"width": 16}}
        for source, split in (("A", "train"), ("B", "test"))
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(ValueError, match="Corpus leakage"):
        read_corpus(path)


def test_native_round_trip_and_window_inventory(tmp_path):
    pytest.importorskip("PIL")
    from brickstudio_ai.evaluation import BM, LDRAW, audit, write_bom
    from brickstudio_ai.facade import compile_facade

    if not BM.exists() or not (LDRAW / "parts/60593c01.dat").exists():
        pytest.skip("requires the built bm tool and local LDraw catalogue")
    path = tmp_path / "model.ldr"
    path.write_text(compile_facade({"width": 12, "feature": "arched", "storefront": "awning"}))
    result = audit(path, plan_out=tmp_path / "plan.json")
    assert result["accepted"], result
    assert result["certificate"]["certified"] == result["pieces"]
    assert result["preassembled_windows"] > 0
    inventory = write_bom(path, tmp_path / "bom.csv")
    with inventory.open() as stream:
        assert sum(int(row["quantity"]) for row in csv.DictReader(stream)) == result["physical_pieces"]


def test_native_rejects_a_disconnected_export(tmp_path):
    pytest.importorskip("PIL")
    from brickstudio_ai.evaluation import BM, LDRAW, audit

    if not BM.exists() or not (LDRAW / "parts/3005.dat").exists():
        pytest.skip("requires the built bm tool and local LDraw catalogue")
    path = tmp_path / "unjoined.ldr"
    path.write_text(
        "0 Disconnected example\n"
        "1 19 0 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n"
        "1 19 100 0 0 1 0 0 0 1 0 0 0 1 3005.dat\n"
    )
    result = audit(path)
    assert result["groups"] == 2
    assert not result["accepted"]
