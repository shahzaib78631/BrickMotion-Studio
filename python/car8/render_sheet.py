"""Render a crisp 2x3 multi-angle studio inspection contact sheet for a car8 .mpd/.ldr model.

Views: Front 3/4, Rear 3/4, Side (+X), Front, Rear, Top-3/4.
Usage: python/.venv/bin/python python/car8/render_sheet.py model.mpd --out sheet.png [--title "Supercar"]
"""
import argparse
import os
import subprocess
import tempfile
from PIL import Image, ImageDraw

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SHOT = os.path.join(ROOT, "native", "build", "render", "bmshot")

# Car space: -Y up, -Z front, +X right.
VIEWS = [
    ("Front 3/4", "420,-210,-460", "0,-26,0"),
    ("Rear 3/4",  "430,-220,460",  "0,-26,0"),
    ("Side",      "640,-80,0",     "0,-22,0"),
    ("Front",     "0,-95,-580",    "0,-24,0"),
    ("Rear",      "0,-105,580",    "0,-24,0"),
    ("Top 3/4",   "300,-480,-340", "0,-16,0"),
]

COMPARISON_VIEWS = [
    ("Front three-quarter", "420,-210,-460", "0,-26,0"),
    ("Side", "680,-26,0", "0,-26,0"),
    ("Front", "0,-26,-570", "0,-26,0"),
    ("Top", "1,-700,0", "0,-26,0"),
]


def render_matched_sheet(models, out_path, cell_w=560, cell_h=360):
    """Render multiple builds under an identical camera and lighting rig."""
    env = dict(os.environ, BM_LDRAW_DIR=os.environ.get("BM_LDRAW_DIR", os.path.join(ROOT, "public", "ldraw")))
    heading, label_height = 34, 28
    sheet = Image.new("RGB", (len(COMPARISON_VIEWS) * cell_w, heading + (cell_h + label_height) * len(models)),
                      (246, 247, 248))
    draw = ImageDraw.Draw(sheet)
    with tempfile.TemporaryDirectory(prefix="car8_matched_") as tmp:
        for column, (view, _, _) in enumerate(COMPARISON_VIEWS):
            draw.text((column * cell_w + 14, 9), view, fill=(31, 42, 56), font_size=16)
        for row, (label, model) in enumerate(models):
            offset = heading + row * (cell_h + label_height)
            draw.text((14, offset + 4), label, fill=(31, 42, 56), font_size=16)
            for column, (_, eye, target) in enumerate(COMPARISON_VIEWS):
                target_png = os.path.join(tmp, f"{row}-{column}.png")
                run = subprocess.run([SHOT, str(model), "--out", target_png, "--size", f"{cell_w}x{cell_h}",
                                      "--eye", eye, "--target", target, "--detail", "0", "--lights-fixed"],
                                     capture_output=True, text=True, env=env, timeout=120)
                if run.returncode:
                    raise ValueError(run.stderr.strip() or f"bmshot exited with status {run.returncode}")
                with Image.open(target_png) as shot:
                    sheet.paste(shot.convert("RGB"), (column * cell_w, offset + label_height))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sheet.save(out_path)


def render_sheet(model, out_path, title="", cell_w=640, cell_h=420, dist_scale=1.0):
    env = dict(os.environ, BM_LDRAW_DIR=os.environ.get("BM_LDRAW_DIR", os.path.join(ROOT, "public", "ldraw")))
    tmp = tempfile.mkdtemp(prefix="car8_sheet_")
    imgs = []
    for label, eye_s, tgt_s in VIEWS:
        ex, ey, ez = [float(v) * dist_scale for v in eye_s.split(",")]
        eye_scaled = f"{ex:.0f},{ey:.0f},{ez:.0f}"
        png = os.path.join(tmp, label.replace(" ", "_").replace("/", "_") + ".png")
        subprocess.run(
            [SHOT, model, "--out", png, "--size", f"{cell_w}x{cell_h}", "--eye", eye_scaled, "--target", tgt_s],
            check=True,
            capture_output=True,
            env=env,
        )
        im = Image.open(png).convert("RGB")
        draw = ImageDraw.Draw(im)
        draw.rectangle([8, 8, 8 + len(label) * 8 + 14, 30], fill=(24, 24, 28))
        draw.text((15, 13), label, fill=(240, 240, 245))
        imgs.append(im)

    cols, rows = 3, 2
    header_h = 36 if title else 0
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h + header_h), (245, 245, 248))
    if title:
        draw = ImageDraw.Draw(sheet)
        draw.rectangle([0, 0, sheet.width, header_h], fill=(20, 22, 26))
        draw.text((16, 11), title, fill=(245, 245, 248))
    for idx, im in enumerate(imgs):
        r, c = divmod(idx, cols)
        sheet.paste(im, (c * cell_w, header_h + r * cell_h))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sheet.save(out_path)
    print(f"sheet -> {out_path} ({sheet.width}x{sheet.height})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=420)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--against", help="render this model first in a matched comparison")
    ap.add_argument("--blind", action="store_true", help="label the comparison Design A and Design B")
    a = ap.parse_args()
    if a.against:
        labels = ("Design A", "Design B") if a.blind else ("Baseline", a.title or "Selected design")
        try:
            render_matched_sheet(list(zip(labels, (a.against, a.model))), a.out, a.width, a.height)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            ap.exit(1, f"car8 shots: {error}\n")
    else:
        render_sheet(a.model, a.out, a.title, a.width, a.height, a.scale)
