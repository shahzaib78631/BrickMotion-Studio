"""Write ordered LDraw files, materials, and reviewed native assembly instructions."""
from __future__ import annotations

from collections import Counter
import csv
from html import escape
import io
import json
import os
from pathlib import Path
import subprocess

import numpy as np

from moc_architect.certify import BM_BIN, LDRAW_DIR

from .affordance_intent import _write_text
from .part_knowledge import part_id


def write_ldraw(folder: Path, title: str, seed, choices) -> tuple[Path, Path]:
    sections = [("scaffold", seed)]
    sections.extend((choice.region, [action.brick for action in choice.fit.additions])
                    for choice in choices if choice.fit is not None)
    flat = [f"0 {title}"]
    mpd = ["0 FILE sculptor-bust.ldr", f"0 {title}", "0 !LDRAW_ORG Unofficial_Model"]
    bodies = []
    for name, bricks in sections:
        flat.append(f"0 // {name}")
        flat.extend(line for brick in bricks for line in (brick.ldraw_line(), "0 STEP"))
        file = f"sculptor-{name}.ldr"
        mpd.extend([f"1 16 0 0 0 1 0 0 0 1 0 0 0 1 {file}", "0 STEP"])
        bodies.extend([f"0 FILE {file}", f"0 {name}", "0 !LDRAW_ORG Unofficial_Submodel"])
        bodies.extend(line for brick in bricks for line in (brick.ldraw_line(), "0 STEP"))
    ldr = folder / "bust.ldr"
    model = folder / "bust.mpd"
    flat.pop()
    _write_text(ldr, "\n".join(flat) + "\n")
    _write_text(model, "\n".join([*mpd, *bodies, "0 NOFILE"]) + "\n")
    return ldr, model


def verify_export(engine, model: Path, bricks) -> dict:
    """Compare actual reloaded placements and rerun static checks after serialization."""
    loaded = engine.load_model(model, check_overlaps=True, check_stability=True)
    pieces = loaded.get("pieces", ())
    if not loaded.get("ok") or len(pieces) != len(bricks):
        raise RuntimeError("The exported LDraw file did not reload with the same piece count")

    def key(part, color, transform):
        return part_id(part), int(color), tuple(np.round(np.asarray(transform).ravel(), 4))

    original = Counter(key(brick.part, brick.color, brick.matrix) for brick in bricks)
    exported = Counter(key(piece["part"], piece["color"], piece["matrix"]) for piece in pieces)
    if original != exported:
        raise RuntimeError("The exported LDraw file changed the poses or materials")
    result = {k: loaded.get(k) for k in ("n_pieces", "groups", "overlaps", "stands")}
    if result["groups"] != 1 or result["overlaps"] != 0 or not result["stands"]:
        raise RuntimeError("The serialized assembly failed the native static checks")
    return result


def plan_assembly(model: Path, folder: Path, *, budget: int = 12) -> dict:
    env = {**os.environ, "BM_LDRAW_DIR": str(LDRAW_DIR)}
    summaries = []
    for order in ("forward", "reverse"):
        path = folder / f"plan-{order}.json"
        try:
            process = subprocess.run(
                [str(BM_BIN), "plan", str(model), "--out", str(path), "--order", order,
                 "--threads", "2", "--budget", str(budget)],
                env=env, capture_output=True, text=True, timeout=budget + 10,
            )
        except subprocess.TimeoutExpired:
            summaries.append({"order": order, "error": "timeout"})
            continue
        _write_text(folder / f"plan-{order}.log", process.stdout + process.stderr)
        if process.returncode or not path.is_file():
            summaries.append({"order": order, "error": "planner failed"})
            continue
        plan = json.loads(path.read_text(encoding="utf-8"))
        cert = plan.get("certificate", {})
        summaries.append({"order": order, "certificate": cert, "complete": plan.get("complete", False)})
        if (plan.get("complete") and cert.get("moves", 0) > 0
                and cert.get("moves") == cert.get("certified") and cert.get("flagged") == 0):
            return {"certified": True, "order": order, "plan": path.name, "attempts": summaries}
    return {"certified": False, "attempts": summaries}


def write_materials(folder: Path, bricks) -> None:
    counts = Counter((brick.part, brick.color) for brick in bricks)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["ldraw_part", "ldraw_color", "quantity"])
    writer.writerows((f"{part}.dat", color, count) for (part, color), count in sorted(counts.items()))
    _write_text(folder / "materials.csv", stream.getvalue())


def write_instructions(folder: Path, title: str, plan_path: str, bricks) -> None:
    plan = json.loads((folder / plan_path).read_text(encoding="utf-8"))
    colors = {f"{i}:0": brick.color for i, brick in enumerate(bricks)}

    def rows(section, prefix=""):
        result = []
        for index, move in enumerate(section["moves"], start=1):
            step = f"{prefix}{index}"
            if "sub" in move:
                result.extend(rows(section["subs"][move["sub"]], prefix=f"{step}."))
            descriptions = []
            for part, key in zip(move["parts"], move["pieces"]):
                color = f" (colour {colors[key]})" if key in colors else ""
                descriptions.append(f"{escape(part)}{color}")
            parts = ", ".join(descriptions)
            if "sub" in move:
                parts = "Attach subassembly · " + parts
            result.append(f"<tr><th scope='row'>{step}</th><td>{parts}</td></tr>")
        return result
    title = escape(title)
    content = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title} — assembly</title>
<style>
body{{font:1rem/1.55 system-ui,sans-serif;color:#2c2219;background:#f3f1eb;margin:2rem auto;max-width:60rem;padding:0 1.2rem}}
h1{{font-family:Georgia,serif;font-weight:normal}} img{{width:100%;height:auto}}
table{{border-collapse:collapse;width:100%;margin-block:1rem}} th,td{{text-align:left;padding:.4rem;border-bottom:1px solid #cdc5b5}}
a{{color:#704022}} ul{{display:flex;gap:1.5rem;flex-wrap:wrap;padding-left:1.2rem}}
</style>
<h1>{title}</h1>
<img src="preview.png" alt="Reference, front and three-quarter views of the LEGO build">
<ul><li><a href="bust.mpd">Editable LDraw model</a></li><li><a href="bust.ldr">LDraw with individual steps</a></li>
<li><a href="materials.csv">Bill of materials</a></li><li><a href="{escape(plan_path)}">Native plan and paths</a></li></ul>
<table><caption>Certified assembly order</caption><thead><tr><th scope="col">Step</th><th scope="col">Parts</th></tr></thead>
<tbody>{''.join(rows(plan))}</tbody></table></html>
"""
    _write_text(folder / "instructions.html", content)
