"""Train the local model and generate a checked LDraw storefront from a brief."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from brickgen.native import ROOT

from .language import FIELDS, prompt_constraints, validate_program

CHECKPOINT = ROOT / "native/data/brickstudio-ai/facade.pt"


def generate(args: argparse.Namespace) -> dict:
    import torch

    from .evaluation import audit, render_gallery, write_bom
    from .facade import compile_facade
    from .model import load_model, sample

    conditions = prompt_constraints(args.prompt)
    if args.constraints:
        overrides = json.loads(args.constraints.read_text())
        if not isinstance(overrides, dict):
            raise ValueError("Constraints must be a JSON object.")
        validate_program(overrides, compiler_controls=True)
        for key, value in overrides.items():
            if key in conditions and value != conditions[key]:
                raise ValueError(f"The brief and constraint file disagree on {key}.")
        conditions.update(overrides)
    if not 1 <= args.attempts <= 12:
        raise ValueError("Attempts must be between 1 and 12.")
    destinations = [path for path in (args.out, args.report, args.plan_out, args.preview, args.bom) if path]
    resolved = [path.resolve() for path in destinations]
    if len(set(resolved)) != len(destinations):
        raise ValueError("Model, report, plan, and preview need different output paths.")
    for path in destinations:
        if path.exists():
            raise FileExistsError(f"Output already exists: {path}")
    if not args.checkpoint.is_file():
        raise FileNotFoundError(f"Façade checkpoint does not exist: {args.checkpoint}")
    torch.set_num_threads(2)
    model = load_model(args.checkpoint)
    pinned = {key: value for key, value in conditions.items() if key in FIELDS}
    decoration = {key: value for key, value in conditions.items() if key not in FIELDS}
    rejections = []
    attempted = set()
    with TemporaryDirectory(prefix="brickstudio-facade-") as folder:
        temp = Path(folder)
        candidate = temp / "candidate.ldr"
        for step in range(args.attempts):
            seed = args.seed + step
            program = {**sample(model, pinned, seed, args.temperature), **decoration}
            signature = tuple(program.items())
            if signature in attempted:
                continue
            attempted.add(signature)
            try:
                candidate.write_text(compile_facade(program))
            except ValueError as error:
                rejections.append({"seed": seed, "program": program, "compiler": str(error)})
                continue
            plan = temp / f"plan-{seed}.json" if args.plan_out else None
            report = audit(candidate, args.budget, plan_out=plan)
            if not report["accepted"]:
                rejections.append({"seed": seed, "program": program, "audit": report})
                continue
            result = {
                "prompt": args.prompt,
                "conditions": conditions,
                "program": program,
                "seed": seed,
                "rejected": rejections,
                "audit": report,
            }
            preview = temp / "preview.png"
            if args.preview:
                render_gallery([(args.prompt, candidate)], preview)
            for path in destinations:
                path.parent.mkdir(parents=True, exist_ok=True)
            artifacts = []
            if args.report:
                artifacts.append((args.report, (json.dumps(result, indent=2, allow_nan=False) + "\n").encode()))
            if args.plan_out:
                artifacts.append((args.plan_out, plan.read_bytes()))
            if args.preview:
                artifacts.append((args.preview, preview.read_bytes()))
            if args.bom:
                bom = temp / "inventory.csv"
                write_bom(candidate, bom)
                artifacts.append((args.bom, bom.read_bytes()))
            artifacts.append((args.out, candidate.read_bytes()))
            written = []
            try:
                for path, data in artifacts:
                    with path.open("xb") as handle:
                        written.append(path)
                        handle.write(data)
            except OSError:
                for path in written:
                    path.unlink(missing_ok=True)
                raise
            return result
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("x", encoding="utf-8") as handle:
            json.dump({"prompt": args.prompt, "conditions": conditions, "rejected": rejections},
                      handle, indent=2, allow_nan=False)
            handle.write("\n")
    last = rejections[-1] if rejections else {}
    reason = last.get("compiler")
    if "audit" in last:
        audit_result = last["audit"]
        reason = (f"overlaps={audit_result['overlaps']}, groups={audit_result['groups']}, "
                  f"stands={audit_result['stands']}, assembly={audit_result['certificate']}")
    raise RuntimeError(f"No façade passed all checks after {len(attempted)} distinct programs. {reason or ''}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fit = commands.add_parser("train", help="train and evaluate the façade design language model")
    fit.add_argument("--corpus", type=Path, required=True)
    fit.add_argument("--out", type=Path, required=True)
    fit.add_argument("--epochs", type=int, default=60)
    fit.add_argument("--seed", type=int, default=31)

    make = commands.add_parser("generate", help="sample and audit a new façade for a text brief")
    make.add_argument("prompt")
    make.add_argument("--checkpoint", type=Path, default=CHECKPOINT)
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--report", type=Path)
    make.add_argument("--plan-out", type=Path)
    make.add_argument("--preview", type=Path)
    make.add_argument("--bom", type=Path)
    make.add_argument("--constraints", type=Path)
    make.add_argument("--seed", type=int, default=31)
    make.add_argument("--temperature", type=float, default=0.9)
    make.add_argument("--attempts", type=int, default=5)
    make.add_argument("--budget", type=float, default=15)
    args = parser.parse_args()

    try:
        if args.command == "train":
            from .training import train

            report = train(args.corpus, args.out, epochs=args.epochs, seed=args.seed)
            print(json.dumps({
                "parameters": report["parameters"],
                "best_epoch": report["best_epoch"],
                "splits": report["splits"],
                "test": {name: metrics["all"] for name, metrics in report["test"].items()},
            }, allow_nan=False))
        else:
            print(json.dumps(generate(args), allow_nan=False))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
