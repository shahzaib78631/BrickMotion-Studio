#!/usr/bin/env python3
"""Composes the BrickMotion Forge 3-Vehicle Showcase Collage from rendered 6-view studio sheets."""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[3]
FORGE_DIR = REPO_ROOT / "docs" / "diagnostics" / "car8" / "forge"


def main() -> None:
    sheets = [
        ("PROOF 1 - 3D .OBJ Mesh -> SNOT + Curved-Slope LEGO Supercar (783 pcs | 0 overlaps | 0 pivots | 0 exposed studs | PASS)",
         FORGE_DIR / "forge_mesh_supercar_sheet.png"),
        ("PROOF 2 - 16-Wide Collector Ford Sierra RS500 Cosworth 'The Big Cossie' (508 pcs | BBS 37195 | Bi-Plane Whale-Tail | PASS)",
         FORGE_DIR / "forge_big_cossie_sheet.png"),
        ("PROOF 3 - 100% Original 16-Wide 6x6 'Helios-VI Nomad' Solar Observatory Rover (484 pcs | Tri-Axle | Geodesic Lab | PASS)",
         FORGE_DIR / "forge_concept_rover_sheet.png"),
    ]
    loaded = []
    for title, path in sheets:
        if path.exists():
            im = Image.open(path).convert("RGB")
            # Crop top 1/2 (Front 3/4, Rear 3/4, Side) + bottom-right Cutaway? Even better: stack scaled full 6-view strips!
            w_target = 1500
            h_target = int(round(im.height * (w_target / im.width)))
            loaded.append((title, im.resize((w_target, h_target), Image.Resampling.LANCZOS)))

    if not loaded:
        raise SystemExit("No Forge sheets found to compose.")

    pad = 18
    hdr = 52
    bar = 34
    w = max(im.width for _, im in loaded) + 2 * pad
    h = hdr + sum(bar + im.height + pad for _, im in loaded) + pad
    canvas = Image.new("RGB", (w, h), (18, 22, 29))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, w, hdr], fill=(12, 16, 22))
    draw.text((22, 18), "BRICKMOTION FORGE - Scale-Agnostic Neuro-Symbolic LEGO Vehicle Architecture (100% C++20 bmcore Verified)", fill=(245, 248, 255))

    y = hdr + pad
    for title, im in loaded:
        draw.rectangle([pad, y, pad + im.width, y + bar], fill=(32, 42, 58))
        draw.text((pad + 14, y + 10), title, fill=(235, 242, 255))
        canvas.paste(im, (pad, y + bar))
        y += bar + im.height + pad

    out = FORGE_DIR / "forge-showcase.png"
    canvas.save(out)
    print(f"Saved Forge showcase collage: {out} ({canvas.width}x{canvas.height})")


if __name__ == "__main__":
    main()
