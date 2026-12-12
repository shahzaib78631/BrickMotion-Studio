#!/usr/bin/env python3
"""BrickMotion CarForge V4 — Trained Local PyTorch MPS Neural Designer, Photo-to-Car & Neural Dream Engine.

Runs our locally trained `CarForge-Net` + `CarCritic-Net` + local CLIP ViT-B/32 (Text + Vision) on Apple Silicon MPS:
  1. Text-to-LEGO-Car: True semantic understanding of ANY prompt (zero regex brittleness!).
  2. Photo / Sketch-to-LEGO-Car (`--image photo.jpg`): Encodes ANY real car photo/sketch with CLIP Vision
     and synthesizes a physically verified 100% legal LEGO MOC matching its silhouette, style & paint!
  3. Neural Dream & Refine (`--dream`): Closed-loop neural-physical-visual search:
     CarForge-Net samples K diverse candidates -> C++ `bm car8 build --check-colours` verifies ->
     Metal `bmshot` renders 224x224 previews -> CLIP Vision + `CarCritic-Net` ranks & picks the winner!

Usage:
  BM_LDRAW_DIR=public/ldraw python/.venv/bin/python python/car8/neural_designer.py \
      --prompt "sleek crimson Italian coastal grand tourer" --dream --out /tmp/neural.car8.json
  BM_LDRAW_DIR=public/ldraw python/.venv/bin/python python/car8/neural_designer.py \
      --image /path/to/ferrari.jpg --dream --out /tmp/photo_car.car8.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
for p in (str(ROOT / "python"), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from brickgen.clip_encoder import ClipEncoder
from train_carforge import CarCriticNet, CarForgeNet

BM_BIN = ROOT / "native" / "build" / "tools" / "bm" / "bm"
BMSHOT_BIN = ROOT / "native" / "build" / "render" / "bmshot"
LDRAW_DIR = Path(os.environ.get("BM_LDRAW_DIR", str(ROOT / "public" / "ldraw")))
MODEL_DIR = ROOT / "native" / "data" / "car8" / "models"
FORGE_CKPT = MODEL_DIR / "carforge_net.pt"
CRITIC_CKPT = MODEL_DIR / "carcritic_net.pt"

SPEED_FRONTS = {
    "supercar_front", "gt_front", "jdm_front", "rally_front", "hypercar_front",
    "muscle_front", "wedge_front", "wagon_front", "lemans_front", "cyber_front",
}
SPEED_CABINS = {
    "supercar_cabin", "gt_cabin", "jdm_cabin", "rally_cabin", "hypercar_cabin",
    "muscle_cabin", "wedge_cabin", "wagon_cabin", "lemans_cabin", "cyber_cabin",
}
SPEED_REARS = {
    "supercar_rear", "gt_rear", "jdm_rear", "rally_rear", "hypercar_rear",
    "muscle_rear", "wedge_rear", "wagon_rear", "lemans_rear", "cyber_rear",
}
LADDER_FRONTS = {"offroad_front", "cybertruck_front", "hover_front", "baja_front", "rig_front"}
LADDER_CABINS = {"offroad_cabin", "cybertruck_cabin", "hover_cabin", "baja_cabin", "rig_cabin"}
LADDER_4X4_REARS = {"offroad_rear", "camper_rear", "cybertruck_rear", "hover_rear", "baja_rear"}
LADDER_6X6_REARS = {"truck6x6_rear", "rig_rear"}


BODY_COLOUR_RGB: dict[int, tuple[int, int, int]] = {
    0: (25, 28, 32),      # Black
    1: (20, 85, 185),     # Blue
    2: (25, 128, 60),     # Green
    4: (195, 24, 30),     # Red
    14: (242, 205, 55),   # Yellow
    15: (238, 240, 244),  # White
    19: (218, 198, 152),  # Tan
    25: (245, 125, 30),   # Orange
    27: (178, 215, 45),   # Lime
    70: (105, 62, 38),    # Brown
    71: (165, 170, 176),  # Light Bluish Grey / Silver
    72: (104, 108, 114),  # Dark Bluish Grey / Gunmetal
    272: (24, 52, 108),   # Dark Blue / Navy
    288: (22, 74, 48),    # British Racing Green
    320: (118, 24, 32),   # Dark Red / Crimson
    323: (112, 182, 224), # Gulf Light Aqua / Cyan
}


def photo_colour_bias(img: Image.Image, body_vocab: list[int], device: torch.device) -> torch.Tensor:
    """Computes a soft log-probability bias from the photo's actual non-background foreground RGB pixels."""
    small = img.resize((96, 96), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float32).reshape(-1, 3)
    # Ignore bright studio backdrop AND soft neutral light-grey floor shadows!
    mx = arr.max(axis=1)
    mn = arr.min(axis=1)
    sat = mx - mn
    fg = arr[~((mx > 188) & (sat < 26))]
    if len(fg) < 40:
        return torch.zeros(len(body_vocab), device=device)
    pal_rgb = np.array([BODY_COLOUR_RGB.get(c, (128, 128, 128)) for c in body_vocab], dtype=np.float32)  # (16, 3)
    fg_sat = fg.max(axis=1) - fg.min(axis=1)
    colorful_frac = float((fg_sat > 45).mean())
    sample = fg[fg_sat > 45] if colorful_frac > 0.28 else fg
    dists = np.linalg.norm(sample[:, None, :] - pal_rgb[None, :, :], axis=-1)
    nearest = dists.argmin(axis=1)
    counts = np.bincount(nearest, minlength=len(body_vocab)).astype(np.float32)
    probs = (counts + 1.0) / (counts.sum() + len(body_vocab))
    bias = np.log(probs)
    bias = bias - bias.max()
    return torch.from_numpy(bias.astype(np.float32)).to(device) * 1.45


def bm_env() -> dict[str, str]:
    env = os.environ.copy()
    env["BM_LDRAW_DIR"] = str(LDRAW_DIR)
    return env


def contrast_interior(pri: int) -> int:
    if pri in (0, 15, 71):
        return 4
    if pri in (4, 272, 288, 320):
        return 19
    return 72


def models_available() -> bool:
    return FORGE_CKPT.exists() and CRITIC_CKPT.exists()


class NeuralCarEngine:
    def __init__(self, device: str | None = None, load_vision: bool = True):
        if not FORGE_CKPT.exists():
            raise FileNotFoundError(f"Trained CarForge-Net checkpoint not found at {FORGE_CKPT}")
        self.device = torch.device(
            device or ("mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu"))
        )
        self.clip = ClipEncoder(device=str(self.device), load_vision=load_vision)

        ckpt = torch.load(FORGE_CKPT, map_location="cpu", weights_only=False)
        self.vocabs: dict[str, list[Any]] = ckpt["vocabs"]
        self.ordinals: dict[str, list[int]] = ckpt["ordinals"]
        self.forge = CarForgeNet(ckpt["head_dims"], width=ckpt["width"], depth=ckpt["depth"], dropout=0.0)
        self.forge.load_state_dict(ckpt["state_dict"])
        self.forge.to(self.device).eval()

        self.critic: CarCriticNet | None = None
        if CRITIC_CKPT.exists():
            cc = torch.load(CRITIC_CKPT, map_location="cpu", weights_only=False)
            self.critic = CarCriticNet(width=cc.get("width", 384), dropout=0.0)
            self.critic.load_state_dict(cc["state_dict"])
            self.critic.to(self.device).eval()

    def _pick(
        self,
        logits: torch.Tensor,
        vocab: list[Any],
        allowed: set[Any] | None = None,
        temperature: float = 0.0,
        rng: torch.Generator | None = None,
    ) -> Any:
        v = logits.detach().float().clone()
        if allowed is not None:
            mask = torch.tensor([item in allowed for item in vocab], dtype=torch.bool, device=v.device)
            if mask.any():
                v[~mask] = -1e9
        if temperature <= 1e-4:
            return vocab[int(v.argmax().item())]
        probs = F.softmax(v / temperature, dim=-1)
        idx = int(torch.multinomial(probs, 1, generator=rng).item())
        return vocab[idx]

    def decode_coherent_spec(
        self,
        logits: dict[str, torch.Tensor],
        temperature: float = 0.0,
        seed: int = 0,
    ) -> dict[str, Any]:
        """Decodes CarForge-Net logits into a 100% platform-coherent CarSpec JSON."""
        g = torch.Generator(device=self.device)
        g.manual_seed(seed + 1337)
        v = self.vocabs

        chassis = self._pick(logits["chassis"][0], v["chassis"], temperature=temperature, rng=g)
        wing_allowed = set(v["wing"]) if chassis == "speed_champ" else ({"gt"} if chassis in ("formula_f1", "dragster_rail") else {"none"})
        cparams = None

        if chassis == "speed_champ":
            front = self._pick(logits["front"][0], v["front"], SPEED_FRONTS, temperature=temperature, rng=g)
            cabin = self._pick(logits["cabin"][0], v["cabin"], SPEED_CABINS, temperature=temperature, rng=g)
            rear = self._pick(logits["rear"][0], v["rear"], SPEED_REARS, temperature=temperature, rng=g)
            mudguard, wheel_face = "18974", "18978b"
        elif chassis == "offroad_4x4":
            front = self._pick(logits["front"][0], v["front"], LADDER_FRONTS - {"hover_front"}, temperature=temperature, rng=g)
            cabin = self._pick(logits["cabin"][0], v["cabin"], LADDER_CABINS - {"hover_cabin"}, temperature=temperature, rng=g)
            rear = self._pick(logits["rear"][0], v["rear"], LADDER_4X4_REARS - {"hover_rear"}, temperature=temperature, rng=g)
            mudguard, wheel_face = "1846", ""
        elif chassis == "offroad_6x6":
            front = self._pick(logits["front"][0], v["front"], {"offroad_front", "cybertruck_front", "rig_front"}, temperature=temperature, rng=g)
            cabin = self._pick(logits["cabin"][0], v["cabin"], {"offroad_cabin", "cybertruck_cabin", "rig_cabin"}, temperature=temperature, rng=g)
            rear = self._pick(logits["rear"][0], v["rear"], LADDER_6X6_REARS, temperature=temperature, rng=g)
            mudguard, wheel_face = "1846", ""
        elif chassis == "parametric":
            ws = self._pick(logits["wheelStyle"][0], v["wheelStyle"], {"hover", "offroad", "staggered"}, temperature=temperature, rng=g)
            lift = int(self._pick(logits["lift"][0], self.ordinals["lift"], {0} if ws == "hover" else {1, 2}, temperature=temperature, rng=g))
            cparams = {"wheelbaseStuds": 10, "rideHeightPlates": lift, "axles": 2, "wheelStyle": ws}
            if ws == "hover":
                front = self._pick(logits["front"][0], v["front"], {"hover_front", "cybertruck_front", "rig_front"}, temperature=temperature, rng=g)
                cabin = self._pick(logits["cabin"][0], v["cabin"], {"hover_cabin", "cybertruck_cabin"}, temperature=temperature, rng=g)
                rear = self._pick(logits["rear"][0], v["rear"], {"hover_rear", "cybertruck_rear", "camper_rear"}, temperature=temperature, rng=g)
            else:
                front = self._pick(logits["front"][0], v["front"], {"baja_front", "offroad_front", "cybertruck_front"}, temperature=temperature, rng=g)
                cabin = self._pick(logits["cabin"][0], v["cabin"], {"baja_cabin", "offroad_cabin", "cybertruck_cabin"}, temperature=temperature, rng=g)
                rear = self._pick(logits["rear"][0], v["rear"], {"baja_rear", "offroad_rear", "cybertruck_rear"}, temperature=temperature, rng=g)
            mudguard, wheel_face = "", ""
        elif chassis == "formula_f1":
            front, cabin, rear, mudguard, wheel_face = "f1_front", "f1_cabin", "f1_rear", "", ""
        elif chassis == "hotrod_drag":
            front, cabin, rear, mudguard, wheel_face = "hotrod_front", "hotrod_cabin", "hotrod_rear", "", "29117a"
        else:  # dragster_rail
            front, cabin, rear, mudguard, wheel_face = "dragster_front", "dragster_cabin", "dragster_rear", "", "18978a"

        wing = self._pick(logits["wing"][0], v["wing"], wing_allowed, temperature=temperature, rng=g)
        livery = self._pick(logits["livery"][0], v["livery"], temperature=temperature, rng=g)
        drive = self._pick(logits["drive"][0], v["drive"], temperature=temperature, rng=g)

        hood_allowed = {"stock"} if chassis in ("formula_f1", "hotrod_drag", "dragster_rail") or front == "rig_front" else set(v["hoodMod"])
        roof_allowed = {"none"} if chassis in ("formula_f1", "dragster_rail") or cabin in ("hypercar_cabin", "rig_cabin") else set(v["roofMod"])
        hood = self._pick(logits["hoodMod"][0], v["hoodMod"], hood_allowed, temperature=temperature, rng=g)
        roof = self._pick(logits["roofMod"][0], v["roofMod"], roof_allowed, temperature=temperature, rng=g)

        glass_tint = self._pick(logits["glassTint"][0], v["glassTint"], temperature=temperature, rng=g)
        glass_code = {"smoke": 40, "clear": 47, "blue": 41, "amber": 46}[glass_tint]
        head_lens = int(self._pick(logits["headLens"][0], v["headLens"], temperature=temperature, rng=g))
        tail_lens = int(self._pick(logits["tailLens"][0], v["tailLens"], temperature=temperature, rng=g))

        pri = int(self._pick(logits["primary"][0], v["bodyColour"], temperature=temperature, rng=g))
        sec = int(self._pick(logits["secondary"][0], v["bodyColour"], temperature=temperature, rng=g))
        acc = int(self._pick(logits["accent"][0], v["bodyColour"], temperature=temperature, rng=g))
        rim = int(self._pick(logits["rim"][0], v["rimColour"], temperature=temperature, rng=g))
        if sec == pri:
            sec = 0 if pri != 0 else 15

        spec: dict[str, Any] = {
            "chassis": chassis,
            "mudguard": mudguard,
            "wheelFace": wheel_face,
            "front": front,
            "cabin": cabin,
            "rear": rear,
            "wing": wing,
            "livery": livery,
            "drive": drive,
            "hoodMod": hood,
            "roofMod": roof,
            "glassTint": glass_tint,
            "palette": {
                "primary": pri,
                "secondary": sec,
                "accent": acc,
                "trim": 0,
                "structure": 72,
                "interior": contrast_interior(pri),
                "headLens": head_lens,
                "tailLens": tail_lens,
                "amberLens": 57,
                "glass": glass_code,
                "rim": rim,
                "chrome": 179,
                "engine": 71,
            },
            "checkOverlaps": True,
            "checkColours": True,
        }
        if cparams is not None:
            spec["chassisParams"] = cparams
        return spec

    def _build_and_score_candidate(
        self,
        idx: int,
        spec: dict[str, Any],
        tmp: Path,
        need_render: bool,
    ) -> dict[str, Any] | None:
        spec_p = tmp / f"cand_{idx}.json"
        ldr_p = tmp / f"cand_{idx}.ldr"
        png_p = tmp / f"cand_{idx}.png"

        def run_bm(s: dict[str, Any]) -> tuple[bool, int, int]:
            spec_p.write_text(json.dumps(s))
            r = subprocess.run(
                [str(BM_BIN), "car8", "build", "--spec", str(spec_p), "--check-colours", "--out", str(ldr_p)],
                env=bm_env(), capture_output=True, text=True,
            )
            ok = (r.returncode == 0) and ("verdict    PASS" in r.stdout) and ldr_p.exists()
            pcs, snot = 0, 0
            m = re.search(r"built\s+(\d+)\s+pieces", r.stdout)
            if m:
                pcs = int(m.group(1))
            sm = re.search(r"SNOT\s+(\d+)%", r.stdout, re.I)
            if sm:
                snot = int(sm.group(1))
            return ok, pcs, snot

        ok, pcs, snot = run_bm(spec)
        if not ok:
            # Repair rare 323 / incompatible mod edge cases automatically
            s2 = json.loads(json.dumps(spec))
            if s2["palette"]["primary"] == 323:
                s2["palette"]["primary"] = 1
            if s2["palette"]["secondary"] == 323:
                s2["palette"]["secondary"] = 0
            ok, pcs, snot = run_bm(s2)
            if ok:
                spec = s2
            else:
                s2["hoodMod"] = "stock"
                s2["roofMod"] = "none"
                ok, pcs, snot = run_bm(s2)
                if ok:
                    spec = s2
                else:
                    return None

        img_arr = None
        if need_render:
            shot = subprocess.run(
                [str(BMSHOT_BIN), str(ldr_p), "--out", str(png_p), "--size", "224x224", "--eye", "330,-148,-310", "--target", "0,-34,0"],
                env=bm_env(), capture_output=True,
            )
            if shot.returncode == 0 and png_p.exists():
                img_arr = np.asarray(Image.open(png_p).convert("RGB"), dtype=np.float32) / 255.0

        return {
            "spec": spec,
            "pieces": pcs,
            "snot_pct": snot,
            "img_arr": img_arr,
        }

    def generate(
        self,
        prompt: str = "",
        image_path: str | Path | None = None,
        dream: bool = False,
        n_candidates: int = 6,
        seed: int = 42,
    ) -> dict[str, Any]:
        t0 = time.time()
        is_image = image_path is not None and str(image_path).strip() != ""
        if is_image:
            im = Image.open(image_path).convert("RGB")
            # Center-pad or fit cleanly to 224x224 preserving aspect ratio on soft light canvas!
            w, h = im.size
            side = max(w, h)
            sq = Image.new("RGB", (side, side), (240, 240, 242))
            sq.paste(im, ((side - w) // 2, (side - h) // 2))
            sq = sq.resize((224, 224), Image.Resampling.LANCZOS)
            arr = np.asarray(sq, dtype=np.float32) / 255.0
            target_np = self.clip.encode_images([arr])[0]
            mod_tag = torch.tensor([[1.0, 0.0]], device=self.device, dtype=torch.float32)
            source_desc = f"Photo: {Path(image_path).name}"
        else:
            _, pooled = self.clip.encode_texts([prompt])
            target_np = pooled[0]
            mod_tag = torch.tensor([[0.0, 1.0]], device=self.device, dtype=torch.float32)
            source_desc = prompt

        z = torch.from_numpy(target_np).unsqueeze(0).to(self.device)
        with torch.no_grad():
            logits = self.forge(z, mod_tag=mod_tag)
        col_bias = photo_colour_bias(im, self.vocabs["bodyColour"], self.device) if is_image else None
        if col_bias is not None:
            logits = dict(logits)
            logits["primary"] = logits["primary"] + col_bias.unsqueeze(0)

        k_total = max(1, n_candidates) if dream else 1
        raw_specs: list[dict[str, Any]] = []
        seen: set[str] = set()
        temps = [0.0, 0.55, 0.75, 0.90, 1.05, 1.20, 1.35, 1.50]
        for i in range(k_total * 2):
            temp = temps[min(i, len(temps) - 1)]
            # For extra dream diversity, also add subtle directional latent exploration on later candidates!
            if i >= 3:
                g_z = torch.Generator(device=self.device)
                g_z.manual_seed(seed + i * 97)
                z_jit = F.normalize(z + 0.08 * torch.randn(z.shape, generator=g_z, device=self.device), dim=-1)
                with torch.no_grad():
                    li = self.forge(z_jit, mod_tag=mod_tag)
                if col_bias is not None:
                    li = dict(li)
                    li["primary"] = li["primary"] + col_bias.unsqueeze(0)
            else:
                li = logits
            s = self.decode_coherent_spec(li, temperature=temp, seed=seed + i * 31)
            sig = json.dumps(s, sort_keys=True)
            if sig not in seen:
                seen.add(sig)
                raw_specs.append(s)
                if len(raw_specs) >= k_total:
                    break

        with tempfile.TemporaryDirectory(prefix="carforge_dream_") as td:
            td_p = Path(td)
            verified: list[dict[str, Any]] = []
            with ThreadPoolExecutor(max_workers=min(6, len(raw_specs))) as ex:
                futs = [ex.submit(self._build_and_score_candidate, i, s, td_p, dream) for i, s in enumerate(raw_specs)]
                for fut in futs:
                    res = fut.result()
                    if res is not None:
                        verified.append(res)

            if not verified:
                raise RuntimeError("Neural designer could not verify any candidate")

            if dream and any(v["img_arr"] is not None for v in verified):
                vis_items = [v for v in verified if v["img_arr"] is not None]
                r_embs = self.clip.encode_images([v["img_arr"] for v in vis_items], batch_size=16)
                r_t = torch.from_numpy(r_embs).to(self.device)
                t_t = z.expand(len(vis_items), -1)
                cos_scores = (r_t * t_t).sum(dim=-1)

                if self.critic is not None:
                    stats = torch.stack([
                        torch.tensor([v["pieces"] / 250.0 for v in vis_items], device=self.device).clamp(0.0, 2.0),
                        torch.tensor([v["snot_pct"] / 40.0 for v in vis_items], device=self.device).clamp(0.0, 2.0),
                        torch.full((len(vis_items),), 1.0 if is_image else 0.0, device=self.device),
                        cos_scores,
                    ], dim=-1)
                    with torch.no_grad():
                        m_log, c_scr = self.critic(r_t, t_t, stats)
                        m_prob = torch.sigmoid(m_log)
                else:
                    m_prob = torch.full_like(cos_scores, 0.5)
                    c_scr = torch.full_like(cos_scores, 0.5)

                for i, v in enumerate(vis_items):
                    v["clip_cos"] = float(cos_scores[i].item())
                    v["critic_match"] = float(m_prob[i].item())
                    v["critic_craft"] = float(c_scr[i].item())
                    v["neural_score"] = 0.55 * v["clip_cos"] + 0.25 * v["critic_match"] + 0.20 * v["critic_craft"]
                vis_items.sort(key=lambda x: -x["neural_score"])
                best = vis_items[0]
            else:
                best = verified[0]
                best["clip_cos"] = 0.0
                best["critic_match"] = 0.0
                best["critic_craft"] = 0.0
                best["neural_score"] = 0.0

        sp = best["spec"]
        mode_tag = ("photo-to-car" if is_image else "neural-text") + ("+dream" if dream else "")
        title = f"CarForge-Net ({sp['front'].replace('_front', '').upper()} / {sp['chassis']})"
        return {
            "engine": f"carforge-v4-mps:{mode_tag}",
            "title": title,
            "source": source_desc,
            "rationale": (
                f"Synthesized by trained CarForge-Net V4 ({'CLIP Vision Photo' if is_image else 'CLIP Text'})"
                + (
                    f" + Neural Dream ({len(verified)} verified Metal renders ranked: CLIP={best['clip_cos']:.3f}, "
                    f"Match={best['critic_match']:.2f}, Craft={best['critic_craft']:.2f})"
                    if dream
                    else ""
                )
                + f" -> {sp['chassis']} ({sp['front']} + {sp['cabin']} + {sp['rear']}, hood={sp['hoodMod']}, roof={sp['roofMod']})."
            ),
            "spec": sp,
            "verification": {
                "pieces": best["pieces"],
                "snot_pct": best["snot_pct"],
                "verdict": "PASS",
                "clip_cos": round(best["clip_cos"], 4),
                "critic_match": round(best["critic_match"], 4),
                "critic_craft": round(best["critic_craft"], 4),
                "candidates_ranked": len(verified),
                "elapsed_s": round(time.time() - t0, 2),
            },
        }


def main() -> int:
    ap = argparse.ArgumentParser(description="CarForge-Net V4 Local PyTorch MPS Neural Designer & Photo-to-LEGO-Car")
    ap.add_argument("--prompt", type=str, default="", help="Free-form natural-language vehicle description")
    ap.add_argument("--image", type=str, default="", help="Path to ANY car photo, render, or sketch (Photo-to-LEGO-Car!)")
    ap.add_argument("--dream", action="store_true", help="Enable Closed-Loop Neural Dream & Refine (CLIP Vision + CarCritic-Net)")
    ap.add_argument("--candidates", type=int, default=6, help="Number of candidates to verify & rank in --dream mode")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=str, default="", help="Write verified .car8.json blueprint to path")
    args = ap.parse_args()

    if not args.prompt and not args.image:
        ap.error("Provide --prompt and/or --image")

    engine = NeuralCarEngine(load_vision=(args.dream or bool(args.image)))
    res = engine.generate(
        prompt=args.prompt,
        image_path=args.image or None,
        dream=args.dream,
        n_candidates=args.candidates,
        seed=args.seed,
    )
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res["spec"], indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
