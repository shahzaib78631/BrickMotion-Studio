#!/usr/bin/env python3
"""BrickMotion CarForge V4 — Supervised `.car8` DSL & SNOT LoRA Dataset Exporter + Qwen2.5-Coder Trainer Generator.

Exports a clean, physically-verified supervised fine-tuning (SFT) instruction dataset in ChatML JSONL format
for fine-tuning a dedicated `.car8` LEGO Master-Builder LLM (Qwen2.5-Coder-3B/7B via Apple Silicon `mlx-lm`
OR NVIDIA Colab A100 with `peft`/`trl`):
  1. Module-Authoring examples: Every verified `.car8` front, cabin, rear & add-on module in `native/data/car8/`
     paired with its exact seam contract, SNOT technique breakdown, and clean DSL source code.
  2. BrickForge Sculpture examples: Procedural `inlineRecipe` SNOT sculptures (power dome, NACA ducts,
     Ecto roof gear, F1 airbox, solar camper panels, freeform hover pods).
  3. 248-Car CarDNA Blueprint examples: Real vehicle prompts & CarDNA V3 specs mapped to valid CarSpec JSON.
  4. Ready-to-run `train_dsl_lora.py` script supporting BOTH Apple Silicon MLX (`mlx_lm.lora`) and Colab/CUDA PEFT!

Usage:
  python/.venv/bin/python python/car8/export_dsl_lora.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

MODULES_DIR = ROOT / "native" / "data" / "car8" / "modules"
ADDONS_DIR = ROOT / "native" / "data" / "car8" / "addons"
DNA_INDEX_PATH = ROOT / "native" / "data" / "car8" / "dna_index.json"
DEFAULT_OUT_DIR = ROOT / "native" / "data" / "car8" / "lora_dsl"

SYSTEM_PROMPT = (
    "You are BrickMotion CarForge-DSL, a master LEGO automotive CAD engineer. "
    "You author 100% physically buildable `.car8` DSL modules and `CarSpec` JSON blueprints in LDraw coordinates "
    "(-Y UP, -Z FRONT, +X RIGHT; 1 stud = 20 LDU, 1 plate = 8 LDU). "
    "Hard rules: steering wheel `3829c01` ALWAYS uses `r0` (facing +Z driver); every enclosed cabin has contrasting `4079` seats; "
    "never create 1-stud pivots or mesh overlaps; use real LEGO legal colours and Speed Champions 3-zone seam contracts."
)


def extract_header_doc(text: str) -> str:
    comments = []
    for ln in text.splitlines()[:10]:
        s = ln.strip()
        if s.startswith("#"):
            comments.append(s.lstrip("#").strip())
        elif s:
            break
    return " ".join(comments)


def build_sft_examples() -> list[dict[str, Any]]:
    examples: list[dict[str, Any]] = []

    # 1. Every verified `.car8` front / cabin / rear module!
    for p in sorted(MODULES_DIR.glob("*.car8")):
        code = p.read_text().strip()
        stem = p.stem
        doc = extract_header_doc(code)
        role = "front assembly" if stem.endswith("_front") else ("cabin & SNOT doors" if stem.endswith("_cabin") else "rear fascia & diffuser")
        snot_count = len(re.findall(r"\[.*\]", code))
        has_mirror = "wingMirror" in code
        has_85861 = "85861" in code

        user_prompts = [
            f"Write a verified BrickMotion `.car8` {role} module `{stem}.car8`. Design goal: {doc or stem}. "
            f"Include exact seam-compliant connectors, zero overlaps, zero pivots"
            + (", aerodynamic 36840+98138 wing mirrors" if has_mirror else "")
            + (", hollow-stud 85861 chrome exhausts" if has_85861 else "")
            + f", and {snot_count} SNOT matrix placements.",
            f"Author the complete `.car8` DSL recipe for `{stem}` ({role}) obeying the Speed Champions / Car8 physical seam contract.",
        ]
        for up in user_prompts:
            examples.append({
                "category": "car8_module_dsl",
                "source": p.name,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": up},
                    {"role": "assistant", "content": f"```car8\n{code}\n```"},
                ],
            })

    # 2. Every universal hood & roof add-on `.car8` recipe!
    for p in sorted(ADDONS_DIR.glob("*.car8")):
        code = p.read_text().strip()
        stem = p.stem
        doc = extract_header_doc(code)
        kind = "universal hood tuning add-on (`hood_mount`)" if stem.startswith("hood_") else "universal roof hardware add-on (`roof_mount` / `roof_mount_narrow`)"
        examples.append({
            "category": "car8_addon_dsl",
            "source": p.name,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Author a verified `.car8` {kind} named `{stem}.car8`: {doc or stem}."},
                {"role": "assistant", "content": f"```car8\n{code}\n```"},
            ],
        })

    # 3. BrickForge inlineRecipe procedural SNOT sculptures & freeform root recipes!
    import brickforge
    for sculpt_kind, kw in [
        ("hood power dome", {"hood_sculpt": "power_dome"}),
        ("hood twin NACA aero ducts", {"hood_sculpt": "naca_ducts"}),
        ("movie ghostbuster Ecto roof gear", {"roof_sculpt": "ecto_gear"}),
        ("Formula / LMP roof snorkel airbox", {"roof_sculpt": "f1_airbox"}),
        ("expedition camper solar roof array", {"roof_sculpt": "solar_panel"}),
    ]:
        dsl = brickforge.compile_sculpture_inline_recipe(**kw).strip()
        if dsl:
            examples.append({
                "category": "inline_sculpture_dsl",
                "source": sculpt_kind,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Write a compact `.car8` `inlineRecipe` sculpture for a {sculpt_kind}."},
                    {"role": "assistant", "content": f"```car8\n{dsl}\n```"},
                ],
            })

    # Freeform `root` verb example
    examples.append({
        "category": "freeform_dsl",
        "source": "freeform_pod",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Create a `freeform` chassis CarSpec JSON with an `inlineRecipe` using the `root` DSL verb for a compact sci-fi hover pod."},
            {"role": "assistant", "content": json.dumps({
                "chassis": "freeform", "front": "none", "cabin": "none", "rear": "none",
                "inlineRecipe": (
                    "group freeform_pod\n"
                    "hull = root 3032 0 0 0 r0 primary\n"
                    "bridge = mate hull @-10 0 10 3003 -10 24 -10 r0 secondary\n"
                    "nose = mate hull @-10 0 -30 15068 -10 0 -10 r0 primary\n"
                ),
                "checkOverlaps": True, "checkColours": True,
            }, indent=2)},
        ],
    })

    # 4. All 248 real CarDNA vehicles -> structured CarSpec JSON supervision!
    if DNA_INDEX_PATH.exists():
        db = json.loads(DNA_INDEX_PATH.read_text())
        for v in db.get("vehicles", []):
            d, t = v["dimensions"], v["techniques"]
            m = v.get("car8_mapping", {})
            pal = brickforge.safe_palette(v.get("palette", {}))
            spec = {
                "chassis": m.get("chassis", "speed_champ"),
                **({"chassisParams": m["chassisParams"]} if m.get("chassis") == "parametric" and "chassisParams" in m else {}),
                "front": m.get("front", "supercar_front"),
                "cabin": m.get("cabin", "supercar_cabin"),
                "rear": m.get("rear", "supercar_rear"),
                "wing": m.get("wing", "gt"),
                "livery": m.get("livery", "solid"),
                "drive": "rhd" if "jdm" in v.get("genres", []) else "lhd",
                "hoodMod": m.get("hoodMod", "stock"),
                "roofMod": m.get("roofMod", "none"),
                "palette": pal,
                "checkOverlaps": True,
                "checkColours": True,
            }
            examples.append({
                "category": "cardna_to_spec",
                "source": v["id"],
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"Design a verified BrickMotion CarSpec JSON inspired by '{v['label']}' "
                            f"(genres={','.join(v.get('genres', [])[:2])}, {d['length_studs']}x{d['width_studs']} studs, "
                            f"SNOT {t['snot_pct']}%)."
                        ),
                    },
                    {"role": "assistant", "content": json.dumps(spec, indent=2)},
                ],
            })

    return examples


TRAINER_SCRIPT = '''#!/usr/bin/env python3
"""Ready-to-run LoRA Fine-Tuning Launcher for BrickMotion CarForge-DSL (Qwen2.5-Coder 3B / 7B).

Supports BOTH:
  1. Local Apple Silicon (M1/M2/M3/M4 Pro, 16GB+ RAM) via `mlx-lm`:
       pip install mlx-lm
       python train_dsl_lora.py --backend mlx --model mlx-community/Qwen2.5-Coder-3B-Instruct-4bit --iters 400
  2. NVIDIA GPU / Google Colab A100/L4/T4 via HuggingFace `transformers` + `peft` + `trl`:
       pip install transformers peft trl datasets accelerate bitsandbytes
       python train_dsl_lora.py --backend peft --model Qwen/Qwen2.5-Coder-7B-Instruct --epochs 4
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run_mlx(model: str, iters: int, lr: float, out_adapter: Path) -> int:
    cmd = [
        sys.executable, "-m", "mlx_lm", "lora",
        "--model", model,
        "--train",
        "--data", str(HERE),
        "--iters", str(iters),
        "--batch-size", "2",
        "--num-layers", "16",
        "--learning-rate", str(lr),
        "--adapter-path", str(out_adapter),
    ]
    print("Running MLX LoRA:", " ".join(cmd))
    return subprocess.call(cmd)


def run_peft(model_name: str, epochs: int, lr: float, out_adapter: Path) -> int:
    import torch
    from datasets import load_dataset
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import SFTConfig, SFTTrainer

    ds = load_dataset("json", data_files={"train": str(HERE / "train.jsonl"), "validation": str(HERE / "valid.jsonl")})
    tok = AutoTokenizer.from_pretrained(model_name, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        model_name,
        torch_dtype=torch.bfloat16 if torch.cuda.is_available() else torch.float16,
        device_map="auto",
        trust_remote_code=True,
    )
    lora_cfg = LoraConfig(
        r=16, lora_alpha=32, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    trainer = SFTTrainer(
        model=model,
        processing_class=tok,
        train_dataset=ds["train"],
        eval_dataset=ds["validation"],
        args=SFTConfig(
            output_dir=str(out_adapter),
            num_train_epochs=epochs,
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            learning_rate=lr,
            bf16=torch.cuda.is_available(),
            logging_steps=10,
            save_strategy="epoch",
            max_length=2048,
        ),
    )
    trainer.train()
    trainer.save_model(str(out_adapter))
    print(f"Saved CarForge-DSL LoRA adapter -> {out_adapter}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["mlx", "peft"], default="mlx")
    ap.add_argument("--model", type=str, default="mlx-community/Qwen2.5-Coder-3B-Instruct-4bit")
    ap.add_argument("--iters", type=int, default=400)
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--out", type=str, default=str(HERE / "adapter"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.backend == "mlx":
        return run_mlx(args.model, args.iters, args.lr, out)
    return run_peft(args.model, args.epochs, args.lr, out)


if __name__ == "__main__":
    sys.exit(main())
'''


def main() -> int:
    ap = argparse.ArgumentParser(description="Export .car8 DSL & CarDNA LoRA Fine-Tuning Dataset + Trainer")
    ap.add_argument("--out-dir", type=str, default=str(DEFAULT_OUT_DIR))
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    examples = build_sft_examples()

    # Deterministic 90/10 split into train.jsonl & valid.jsonl (exact mlx-lm & HuggingFace TRL format!)
    train_rows, valid_rows = [], []
    for i, ex in enumerate(examples):
        row = {"messages": ex["messages"]}
        if i % 10 == 9:
            valid_rows.append(row)
        else:
            train_rows.append(row)

    (out_dir / "train.jsonl").write_text("\n".join(json.dumps(r) for r in train_rows) + "\n")
    (out_dir / "valid.jsonl").write_text("\n".join(json.dumps(r) for r in valid_rows) + "\n")
    (out_dir / "train_dsl_lora.py").write_text(TRAINER_SCRIPT)
    (out_dir / "train_dsl_lora.py").chmod(0o755)

    cats: dict[str, int] = {}
    for ex in examples:
        cats[ex["category"]] = cats.get(ex["category"], 0) + 1
    summary = {
        "total_examples": len(examples),
        "train": len(train_rows),
        "valid": len(valid_rows),
        "categories": cats,
        "files": ["train.jsonl", "valid.jsonl", "train_dsl_lora.py"],
    }
    (out_dir / "dataset_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
