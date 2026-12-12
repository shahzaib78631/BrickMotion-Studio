import json
from pathlib import Path

import pytest

from booklet_mpd.solve import main

ROOT = Path(__file__).resolve().parents[2]
PDF = ROOT / ".cache/instructions/omr-catalog/pdf/10885-6269902.pdf"
REFERENCE = Path("/Users/mac/Projects/BrickMotion-Data/omr/models/10885-1/10885-1.mpd")


@pytest.mark.skipif(not PDF.exists() or not REFERENCE.exists(), reason="requires local booklet and independent OMR model")
def test_complete_puzzle_and_wrong_piece_rejection(tmp_path):
    import subprocess
    import sys

    model = tmp_path / "animals.mpd"
    assert main([str(PDF), "--out", str(model)]) == 0
    report = tmp_path / "score.json"
    verifier = [sys.executable, str(ROOT / "scripts/verify_booklet_build.py"), str(model),
                str(REFERENCE), "--set", "10885", "--report", str(report)]
    subprocess.run(verifier, check=True)
    assert json.loads(report.read_text())["correct_parts"] == 15
    # Swap body and head while keeping the full inventory and piece count.
    content = model.read_text().replace("31111p03.dat", "placeholder.dat")
    model.write_text(content.replace("31111p04.dat", "31111p03.dat").replace("placeholder.dat", "31111p04.dat"))
    assert subprocess.run(verifier).returncode == 1
    assert json.loads(report.read_text())["complete_animals"] == 4
