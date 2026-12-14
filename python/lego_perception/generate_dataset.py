#!/usr/bin/env python3
"""
Phase 1 Synthetic Ground-Truth Dataset Generator for Human-Grade Image-to-LEGO (SNOT).

Uses BrickMotion-Studio's native Metal renderer (`bmshot --aov`) to generate exact
pixel-aligned training samples from LDraw models:
  - rgb.png           : Studio-lit ABS plastic render (--studio)
  - instance_id.bin   : Exact uint32[H, W] piece-instance map (0 = bg, i+1 = piece i)
  - instance_id.png   : False-color instance segmentation visualization
  - seam_edges.png    : Exact pixel-level brick-seam boundary map (zero Canny noise)
  - meta.json         : Camera intrinsics/extrinsics, bounds, .pbg part multiset,
                        and per-piece 6-DoF LDU pose + discrete 24-rotation index
                        + 2D bounding box + visible pixel count

Supports BOTH:
  - Architecture A: 2D Seam & Part-Instance Segmenter + .pbg-masked Part Classifier
  - Architecture C: SNOT Autoregressive Brick Transformer + bmshot Test-Time Verifier
"""
from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
BMSHOT = REPO_ROOT / "native/build/render/bmshot"
MODELS_DIR = REPO_ROOT / "public/ldraw/models"

# 24 proper cube rotations (det = +1) for discrete SNOT orientation classification
def _build_rot24() -> np.ndarray:
    rots = []
    axes = [
        np.array([1, 0, 0]), np.array([-1, 0, 0]),
        np.array([0, 1, 0]), np.array([0, -1, 0]),
        np.array([0, 0, 1]), np.array([0, 0, -1]),
    ]
    for a in axes:
        for b in axes:
            if np.dot(a, b) != 0:
                continue
            c = np.cross(a, b)
            M = np.stack([a, b, c], axis=1).astype(np.float64)
            if round(np.linalg.det(M)) == 1:
                rots.append(M)
    return np.stack(rots, axis=0)  # (24, 3, 3)

ROT24 = _build_rot24()

# Studio-style clean backgrounds (R, G, B in 0..255)
STUDIO_BGS = [
    (245, 199, 148),  # warm peach (BrickLink Studio / Rebrickable MOC style)
    (245, 245, 245),  # pure white studio
    (232, 236, 242),  # cool light gray
    (242, 235, 224),  # warm cream
    (216, 228, 240),  # soft sky blue
    (230, 238, 226),  # soft sage
]


def nearest_rot24(rot9: List[float]) -> Tuple[int, float]:
    """Map a 3x3 row-major rotation matrix to its nearest discrete 24-rotation index + Frobenius error."""
    M = np.array(rot9, dtype=np.float64).reshape(3, 3)
    diffs = np.linalg.norm(ROT24 - M[None, :, :], axis=(1, 2))
    idx = int(np.argmin(diffs))
    return idx, float(diffs[idx])


def render_one_view(task: dict) -> Optional[dict]:
    model_path = Path(task["model_path"])
    sample_dir = Path(task["sample_dir"])
    sample_dir.mkdir(parents=True, exist_ok=True)
    rgb_path = sample_dir / "rgb.png"

    az = task["azimuth"]
    el = task["elevation"]
    fov = task["fov"]
    bg = task["bg"]
    size = task["size"]

    cmd = [
        str(BMSHOT),
        str(model_path),
        "--out", str(rgb_path),
        "--aov", str(sample_dir),
        "--size", size,
        "--azimuth", f"{az:.4f}",
        "--elevation", f"{el:.4f}",
        "--fov", f"{fov:.1f}",
        "--background", f"{bg[0]},{bg[1]},{bg[2]}",
    ]
    if task.get("studio", True):
        cmd.append("--studio")

    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    meta_path = sample_dir / "meta.json"
    if res.returncode != 0 or not rgb_path.exists() or not meta_path.exists():
        return None

    meta = json.loads(meta_path.read_text())
    pieces = meta.get("pieces", [])
    if not pieces:
        return None

    # Enrich meta.json with:
    # 1. Exact discrete 24-rotation class + 4-LDU quantized coordinates per piece
    # 2. Exact .pbg-style inventory multiset: {"<part>|<color>": count}
    inv = Counter()
    n_visible = 0
    for pc in pieces:
        rot_idx, rot_err = nearest_rot24(pc["rot"])
        pc["rot24"] = rot_idx
        pc["rot24_err"] = round(rot_err, 5)
        pc["pos_4ldu"] = [int(round(v / 4.0)) for v in pc["pos"]]
        inv[f"{pc['part']}|{pc['color']}"] += 1
        if pc["visible_pixels"] > 0:
            n_visible += 1

    meta["model_name"] = model_path.name
    meta["num_pieces"] = len(pieces)
    meta["num_visible_pieces"] = n_visible
    meta["inventory"] = dict(inv)
    meta_path.write_text(json.dumps(meta, indent=2))

    return {
        "sample_dir": str(sample_dir),
        "model": model_path.name,
        "num_pieces": len(pieces),
        "num_visible": n_visible,
        "azimuth": round(az, 4),
        "elevation": round(el, 4),
    }


def make_contact_sheet(sample_dir: Path, out_path: Path) -> None:
    """Create a 3-panel inspection strip: RGB | Instance Segmentation | Exact Brick-Seam Edges."""
    rgb = np.array(Image.open(sample_dir / "rgb.png").convert("RGB"))
    inst = np.array(Image.open(sample_dir / "instance_id.png").convert("RGB"))
    edges = np.array(Image.open(sample_dir / "seam_edges.png").convert("RGB"))

    def lbl(im: np.ndarray, text: str) -> np.ndarray:
        out = im.copy()
        cv2.rectangle(out, (8, 8), (270, 38), (20, 20, 20), -1)
        cv2.putText(out, text, (16, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
        return out

    strip = np.concatenate([
        lbl(rgb, "Studio RGB"),
        lbl(inst, "Piece Instance IDs"),
        lbl(edges, "Exact Seam Edges"),
    ], axis=1)
    scale = min(1.0, 1440.0 / strip.shape[1])
    if scale < 1.0:
        strip = cv2.resize(strip, (int(strip.shape[1] * scale), int(strip.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    Image.fromarray(strip).save(out_path)


def discover_models(explicit_models: List[str], models_dir: Path, max_models: int, seed: int) -> List[Path]:
    if explicit_models:
        return [Path(m).resolve() for m in explicit_models if Path(m).exists()]
    cands = sorted(models_dir.glob("*.mpd")) + sorted(models_dir.glob("*.ldr"))
    rng = random.Random(seed)
    rng.shuffle(cands)
    return cands[:max_models]


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate synthetic bmshot AOV dataset for Image-to-LEGO")
    ap.add_argument("--out-dir", default=str(REPO_ROOT / "data/lego_perception_synth"))
    ap.add_argument("--models-dir", default=str(REPO_ROOT / "dist/data/bricknet"), help="Directory containing .mpd/.ldr models")
    ap.add_argument("--models", nargs="*", default=[], help="Explicit .mpd/.ldr paths")
    ap.add_argument("--max-models", type=int, default=60)
    ap.add_argument("--views-per-model", type=int, default=4)
    ap.add_argument("--size", default="512x384")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-studio", action="store_true")
    ap.add_argument("--preview-out", default="", help="Optional path to save a 3-panel contact sheet of the first sample")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    models = discover_models(args.models, Path(args.models_dir), args.max_models, args.seed)
    if not models:
        print("No models found!", file=sys.stderr)
        sys.exit(1)

    rng = random.Random(args.seed)
    tasks = []
    for mi, mpath in enumerate(models):
        stem = mpath.stem.replace(" ", "_")
        for vi in range(args.views_per_model):
            # Spread azimuth evenly around 360° with random jitter
            az = (2.0 * math.pi * vi / max(1, args.views_per_model)) + rng.uniform(-0.35, 0.35)
            el = rng.uniform(0.16, 0.48)  # ~9° to 28° elevation
            fov = rng.uniform(26.0, 35.0)
            bg = rng.choice(STUDIO_BGS)
            tasks.append({
                "model_path": str(mpath),
                "sample_dir": str(out_dir / f"{stem}_v{vi:02d}"),
                "azimuth": az,
                "elevation": el,
                "fov": fov,
                "bg": bg,
                "size": args.size,
                "studio": not args.no_studio,
            })

    t0 = time.time()
    manifest_path = out_dir / "dataset_manifest.jsonl"
    ok_samples: List[dict] = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = [ex.submit(render_one_view, t) for t in tasks]
        for f in as_completed(futs):
            rec = f.result()
            if rec is not None:
                ok_samples.append(rec)

    ok_samples.sort(key=lambda r: r["sample_dir"])
    with open(manifest_path, "w") as mf:
        for rec in ok_samples:
            mf.write(json.dumps(rec) + "\n")

    dt = time.time() - t0
    print(f"Generated {len(ok_samples)}/{len(tasks)} AOV samples in {dt:.2f}s ({len(ok_samples)/max(dt,1e-3):.2f} samples/sec)")
    print(f"Manifest: {manifest_path}")

    if args.preview_out and ok_samples:
        make_contact_sheet(Path(ok_samples[0]["sample_dir"]), Path(args.preview_out))
        print(f"Saved preview: {args.preview_out}")


if __name__ == "__main__":
    main()
