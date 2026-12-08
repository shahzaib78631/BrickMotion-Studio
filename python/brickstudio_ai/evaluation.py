"""Audit exported builds and render matched orthographic LDraw previews."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from assembly_model.ldraw import LDrawLibrary
from booklet_mpd.solver.picture import colour_rgb
from booklet_mpd.solver.render import mesh, rasterize
from brickgen.native import BrickGenNative, ROOT

BM = ROOT / "native/build/tools/bm/bm"
LDRAW = ROOT / "public/ldraw"
CERTIFICATE_ERRORS = ("floating", "crossings", "offAxis", "flagged", "unjoined")
# These official LDraw shortcuts place their frame and pane at their own origin.
WINDOW_UNITS = {
    "60592c01.dat": ("60592.dat", "60601.dat"),
    "60593c01.dat": ("60593.dat", "60602.dat"),
}
CLEAR = 47
VIEWS = (("Front", (0, 0, -1)), ("Three-quarter", (0.65, -0.40, -1)))
BACKGROUND = (245, 244, 239)
INK = (46, 46, 41)


def _native_command(bm: Path, args: list[str], timeout: float) -> str:
    env = {**os.environ, "BM_LDRAW_DIR": str(LDRAW),
           "BM_SHADOW_DIR": str(ROOT / "vendor/LDCadShadowLibrary")}
    result = subprocess.run([str(bm), *args], env=env, timeout=timeout,
                            text=True, capture_output=True)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"bm {args[0]} failed ({result.returncode}): {detail}")
    return result.stdout


def _all_moves(plan: dict) -> list[dict]:
    return [*plan["moves"], *(move for child in plan["subs"] for move in _all_moves(child))]


def audit(path: Path, budget: float = 15.0, *, bm: Path = BM,
          plan_out: Path | None = None) -> dict:
    """Re-import the export and independently certify every planned insertion."""
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("assembly planning budget must be positive and finite")
    path = path.resolve(strict=True)
    loaded = json.loads(_native_command(bm, ["load", str(path), "--check-geometry", "--json"], 30))
    geometry = loaded["geometryAudit"]
    piece_count = loaded["pieces"]
    geometry_ok = (piece_count > 0 and geometry["structurallyComplete"] is True
                   and not any(loaded[key] for key in ("cycles", "missing", "skippedLines")))
    report = {
        "accepted": False,
        "pieces": piece_count,
        "geometry_complete": geometry_ok,
        "geometry_issues": {"missing": loaded["missing"], "cycles": loaded["cycles"],
                            "skipped_lines": loaded["skippedLines"], "parts": geometry["issues"]},
        "overlaps": None,
        "groups": None,
        "stands": None,
        "certificate": None,
        "plan_complete": None,
        "not_checked": ["part-colour availability", "physical load and clutch strength",
                        "physical assembly and handling"],
    }
    if not geometry_ok:
        return report

    engine = BrickGenNative(use_studio=False)
    try:
        model = engine.load_model(path, check_overlaps=True, check_stability=True)
    finally:
        engine.close()
    if not model["ok"] or model["n_pieces"] != piece_count:
        raise RuntimeError(f"native evaluators disagree on the export: {model.get('error', 'piece count mismatch')}")
    for key in ("overlaps", "groups", "largest_group", "stands", "unsupported", "tipping", "margin"):
        report[key] = model[key]
    windows = sum(piece["part"] in WINDOW_UNITS for piece in model["pieces"])
    report["physical_pieces"] = piece_count + windows
    report["preassembled_windows"] = windows
    if windows:
        report["not_checked"].append("glass insertion within preassembled window units")

    with TemporaryDirectory(prefix="brickstudio-audit-") as directory:
        raw_plan = Path(directory) / "plan.json"
        try:
            _native_command(bm, ["plan", str(path), "--no-studio", "--threads", "1",
                                 "--budget", str(budget), "--out", str(raw_plan)], budget + 30)
        except subprocess.TimeoutExpired:
            report["plan_error"] = "assembly certification process timed out"
            return report
        plan_bytes = raw_plan.read_bytes()
    plan = json.loads(plan_bytes)
    certificate = plan["certificate"]
    moves = _all_moves(plan)
    covered = [piece for move in plan["moves"] for piece in move["pieces"]]
    report["plan_complete"] = plan["complete"]
    report["certificate"] = certificate
    report["uncertified_moves"] = [
        {key: move[key] for key in ("parts", "flag", "blocker", "failed") if key in move}
        for move in moves if move.get("certified") is not True
    ][:12]
    report["accepted"] = (
        model["overlaps"] == 0 and model["groups"] == 1 and model["largest_group"] == piece_count
        and model["stands"] is True and model["unsupported"] == 0 and model["tipping"] == 0
        and plan["complete"] is True and len(covered) == len(set(covered)) == piece_count
        and certificate["certified"] == certificate["moves"] == len(moves) > 0
        and all(certificate[key] == 0 for key in CERTIFICATE_ERRORS)
        and all(move.get("certified") is True for move in moves)
    )
    if plan_out is not None:
        with plan_out.open("xb") as handle:
            handle.write(plan_bytes)
    return report


def _model_pieces(path: Path, engine: BrickGenNative) -> list[dict]:
    model = engine.load_model(path.resolve(strict=True))
    if not model["ok"] or not model["pieces"]:
        raise ValueError(f"no LDraw parts found in {path}")
    return model["pieces"]


def _physical_parts(piece: dict) -> tuple[tuple[str, int], ...]:
    part, color = piece["part"], piece["color"]
    if part in WINDOW_UNITS:
        frame, glass = WINDOW_UNITS[part]
        return (frame, color), (glass, CLEAR)
    return ((part, color),)


def write_bom(model: Path, output: Path) -> Path:
    """Write physical counts by LDraw part ID and colour, including both window pieces."""
    engine = BrickGenNative(use_studio=False)
    try:
        counts = Counter(part for piece in _model_pieces(model, engine) for part in _physical_parts(piece))
    finally:
        engine.close()
    with output.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("ldraw_part", "ldraw_color", "quantity"))
        writer.writerows((part.removesuffix(".dat"), color, count)
                         for (part, color), count in sorted(counts.items()))
    return output


def _mesh_for_export(path: Path, library: LDrawLibrary, engine: BrickGenNative) -> tuple[np.ndarray, ...]:
    triangles, materials, owners = [], [], []
    for index, piece in enumerate(_model_pieces(path, engine)):
        transform = np.asarray(piece["matrix"]).reshape(4, 4)
        for part, color in _physical_parts(piece):
            local = mesh(library, part)
            if not len(local):
                raise ValueError(f"no LDraw mesh for {part} in {path}")
            triangles.append(local @ transform[:3, :3].T + transform[:3, 3])
            materials.append(np.full(len(local), color, np.int32))
            owners.append(np.full(len(local), index, np.int32))
    return tuple(np.concatenate(collection) for collection in (triangles, materials, owners))


def _panel(triangles: np.ndarray, materials: np.ndarray, owners: np.ndarray,
           axes: np.ndarray, centre: np.ndarray, scale: float, size: int) -> Image.Image:
    eye = -axes[2]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
    normals[normals @ eye < 0] *= -1
    light = eye * 0.55 - axes[0] * 0.40 - axes[1] * 0.72
    light /= np.linalg.norm(light)
    shade = 0.58 + 0.42 * np.maximum(normals @ light, 0)
    palette = {int(code): colour_rgb(int(code)) for code in np.unique(materials)}
    rgb = np.array([palette[int(code)] for code in materials]) * shade[:, None]

    projected = (triangles - centre) @ axes.T
    projected[:, :, :2] = projected[:, :, :2] * scale + (size - 1) / 2
    solid = np.flatnonzero(materials != CLEAR)
    panes = np.flatnonzero(materials == CLEAR)
    depth, visible_triangles = rasterize(projected[solid], solid, (size, size))
    visible = visible_triangles >= 0
    visible_pieces = np.full((size, size), -1, np.int32)
    visible_pieces[visible] = owners[visible_triangles[visible]]
    seams = np.zeros((size, size), dtype=bool)
    seams[:, 1:] |= visible_pieces[:, 1:] != visible_pieces[:, :-1]
    seams[1:, :] |= visible_pieces[1:, :] != visible_pieces[:-1, :]
    pixels = np.full((size, size, 3), BACKGROUND, np.uint8)
    pixels[visible] = rgb[visible_triangles[visible]].astype(np.uint8)
    pixels[seams & visible] = (pixels[seams & visible] * 0.76).astype(np.uint8)
    if len(panes):
        glass_depth, glass_triangles = rasterize(projected[panes], panes, (size, size))
        front = glass_depth < depth
        tinted = rgb[glass_triangles[front]] * np.array([0.81, 0.91, 0.98])
        pixels[front] = (pixels[front] * 0.53 + tinted * 0.47).astype(np.uint8)
    return Image.fromarray(pixels)


def render_gallery(entries: list[tuple[str, Path]], output: Path, *, panel_size: int = 420) -> Path:
    """Use the same world origin, scale, viewing angles, and lighting for every row."""
    if not entries or panel_size < 120:
        raise ValueError("provide one or more builds and a panel size of at least 120 pixels")
    library = LDrawLibrary(str(LDRAW))
    engine = BrickGenNative(use_studio=False)
    try:
        builds = [_mesh_for_export(path, library, engine) for _, path in entries]
    finally:
        engine.close()
    all_points = np.concatenate([triangles.reshape(-1, 3) for triangles, _, _ in builds])
    centre = (all_points.min(axis=0) + all_points.max(axis=0)) / 2
    bases = []
    for _, direction in VIEWS:
        eye = np.asarray(direction) / np.linalg.norm(direction)
        right = np.cross(eye, [0, 1, 0])
        right /= np.linalg.norm(right)
        bases.append(np.stack((right, np.cross(right, eye), -eye)))
    extent = max(float(np.abs((all_points - centre) @ axes[:2].T).max()) for axes in bases)
    if not math.isfinite(extent) or extent <= 0:
        raise ValueError("no finite model extent for preview")

    margin, header = 16, 34
    row_height = panel_size + header
    width = panel_size * len(VIEWS) + margin * 2
    sheet = Image.new("RGB", (width, row_height * len(entries) + header + margin), BACKGROUND)
    labels = ImageDraw.Draw(sheet)
    heading = ImageFont.load_default(size=18)
    caption = ImageFont.load_default(size=14)
    scale = (panel_size - 40) / (2 * extent)
    for col, (name, _) in enumerate(VIEWS):
        labels.text((margin + (col + 0.5) * panel_size, header / 2), name, anchor="mm",
                    fill=INK, font=caption)
    for row, ((title, _), build) in enumerate(zip(entries, builds)):
        top = header + row_height * row
        labels.line((margin, top, width - margin, top), fill=(212, 210, 203))
        labels.text((margin, top + 8), title, fill=INK, font=heading)
        for col, axes in enumerate(bases):
            panel = _panel(*build, axes, centre, scale * 2, panel_size * 2)
            sheet.paste(panel.resize((panel_size, panel_size), Image.Resampling.LANCZOS),
                        (margin + col * panel_size, top + header))
    with output.open("xb") as handle:
        sheet.save(handle, format="PNG")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("audit", help="check native CAD geometry and assembly")
    check.add_argument("model", type=Path)
    check.add_argument("--budget", type=float, default=15.0)
    check.add_argument("--plan-out", type=Path)
    gallery = commands.add_parser("gallery", help="render geometry with matching cameras")
    gallery.add_argument("models", nargs="+", type=Path)
    gallery.add_argument("--labels", nargs="+")
    gallery.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "audit":
        result = audit(args.model, args.budget, plan_out=args.plan_out)
        print(json.dumps(result, indent=2, allow_nan=False))
        if not result["accepted"]:
            parser.exit(1)
    else:
        labels = args.labels or [path.stem for path in args.models]
        if len(labels) != len(args.models):
            gallery.error("supply one label per model")
        render_gallery(list(zip(labels, args.models)), args.out)


if __name__ == "__main__":
    main()
