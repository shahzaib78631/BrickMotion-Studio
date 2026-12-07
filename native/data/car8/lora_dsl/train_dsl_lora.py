#!/usr/bin/env python3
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
