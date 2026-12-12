"""Extract this edition's reviewed observations from the supplied PDF and search fresh poses."""
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

ROOT = Path(__file__).resolve().parents[3]
PROFILE = ROOT / "benchmarks/booklet-mpd/30023-small-set-input.json"


def reconstruct(doc, digest, max_steps, quiet):
    profile = json.loads(PROFILE.read_text())
    if profile["source"]["sha256"] != digest:
        raise ValueError("The layer profile requires the reviewed edition of booklet 30023")
    with TemporaryDirectory(prefix="brickmotion-booklet-") as tmp:
        folder = Path(tmp)
        for step in profile["steps"]:
            page = doc[step["page"] - 1]
            if "sourceRendering" in step:
                bounds, = page.get_image_rects(step["xref"])
                image = page.get_pixmap(clip=bounds)
            else:
                image = pymupdf.Pixmap(doc, step["xref"])
            path = folder / f"step-{step['number']}.png"
            image.save(path)
            step["image"] = str(path)
            if "compound" in step:
                path = folder / "compound.png"
                pymupdf.Pixmap(doc, step["compound"]["xref"]).save(path)
                step["compound"]["image"] = str(path)
        observations = folder / "observations.json"
        observations.write_text(json.dumps(profile))
        command = [sys.executable, str(ROOT / "scripts/solve_small_booklet.py"),
                   "--input", str(observations), "--track-base", "--reviewed-layers",
                   "--beam", "2", "--out-dir", str(folder)]
        if max_steps is not None:
            command.extend(["--max-steps", str(max_steps)])
        subprocess.run(command, check=True, cwd=ROOT, stdout=subprocess.DEVNULL if quiet else sys.stderr)
        result = json.loads((folder / "model.json").read_text())
        return (folder / "model.mpd").read_text(), {
            "set": profile["set"], "solver": "reviewed tower layers", "pdf_sha256": digest,
            "parts_exported": sum(map(len, result["groups"])), "steps_exported": len(result["groups"]),
            "partial": len(result["groups"]) < len(profile["steps"]),
            "perception": profile["perception"], "pose_verification": "requires independent scoring",
        }
