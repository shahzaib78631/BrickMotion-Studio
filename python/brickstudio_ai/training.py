"""Fit the design language model and score it on untouched CAD source groups."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from .language import FIELDS, PAD_ID, Program, validate_program
from .model import CountPrior, DesignLM, FIELD_VALUES, VERSION, _query, training_example


@dataclass(frozen=True)
class Record:
    source: str
    group: str
    program: Program


def read_corpus(path: Path) -> dict[str, list[Record]]:
    splits: dict[str, list[Record]] = {name: [] for name in ("train", "validation", "test")}
    seen: dict[tuple[str, str], str] = {}
    for index, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        split, group, source = row["split"], row["group"], row["source"]
        program = row["program"]
        if split not in splits or not group or not source:
            raise ValueError(f"Invalid corpus split or provenance on line {index}.")
        for key in (("group", group), ("source", source)):
            assigned = seen.setdefault(key, split)
            if split != assigned:
                raise ValueError(f"Corpus leakage across splits for {key[0]} {key[1]!r}.")
        validate_program(program)
        if program:
            splits[split].append(Record(source, group, program))
    if any(not rows for rows in splits.values()):
        raise ValueError("The corpus needs nonempty train, validation, and test splits.")
    return splits


def _padded(sequences: list[list[int]], padding: int) -> torch.Tensor:
    length = max(map(len, sequences))
    return torch.tensor([row + [padding] * (length - len(row)) for row in sequences])


def _tasks(records: list[Record]) -> list[tuple[Record, str, Program]]:
    tasks = []
    for record in records:
        for field in FIELDS:
            if field not in record.program:
                continue
            known = [key for key in FIELDS if key in record.program and key != field]
            digest = hashlib.sha256(f"{record.source}:{field}".encode()).digest()
            random.Random(digest).shuffle(known)
            # Compare a clean marginal forecast and a small, reproducible brief.
            tasks.append((record, field, {}))
            if known:
                keys = known[:max(1, len(known) // 2)]
                tasks.append((record, field, {key: record.program[key] for key in keys}))
    return tasks


def score(model: DesignLM, prior: CountPrior, records: list[Record]) -> dict:
    tasks = _tasks(records)
    totals: dict[str, dict[str, dict[str, list[tuple[float, bool]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    model.eval()
    with torch.inference_mode():
        for start in range(0, len(tasks), 128):
            batch = tasks[start:start + 128]
            sequences = [_query(known, field) for _, field, known in batch]
            logits = model(_padded(sequences, PAD_ID))
            for index, (record, field, known) in enumerate(batch):
                probs = logits[index, len(sequences[index]) - 1, FIELD_VALUES[field]].softmax(0)
                predictions = (
                    ("transformer", probs),
                    ("global_frequency", prior.distribution(field, known, conditional=False)),
                    ("conditional_frequency", prior.distribution(field, known, conditional=True)),
                )
                target = FIELDS[field].index(record.program[field])
                for name, dist in predictions:
                    outcome = (-math.log(max(float(dist[target]), 1e-12)), int(dist.argmax()) == target)
                    totals[name]["all"][record.group].append(outcome)
                    totals[name]["conditioned" if known else "unconditioned"][record.group].append(outcome)
                    totals[name][field][record.group].append(outcome)

    results: dict[str, dict] = {}
    for name, sections in totals.items():
        results[name] = {}
        for section, groups in sections.items():
            scores = [tuple(sum(items) / len(rows) for items in zip(*rows)) for rows in groups.values()]
            results[name][section] = {
                "nll": sum(row[0] for row in scores) / len(scores),
                "accuracy": sum(row[1] for row in scores) / len(scores),
                "groups": len(groups),
                "targets": sum(map(len, groups.values())),
            }
    return results


def train(corpus: Path, out: Path, *, epochs: int = 60, seed: int = 31) -> dict:
    if epochs < 1:
        raise ValueError("Training needs at least one epoch.")
    torch.set_num_threads(2)
    torch.manual_seed(seed)
    rng = random.Random(seed)
    records = read_corpus(corpus)
    programs = [record.program for record in records["train"]]
    prior = CountPrior(programs)
    model = DesignLM()
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.0016, weight_decay=0.02)
    order = list(range(len(programs)))
    best_loss = math.inf
    best_epoch = 0
    best_weights = {}
    for epoch in range(1, epochs + 1):
        model.train()
        rng.shuffle(order)
        for start in range(0, len(order), 48):
            examples = [training_example(programs[i], rng) for i in order[start:start + 48]]
            x, y = (list(items) for items in zip(*examples))
            logits = model(_padded(x, PAD_ID))
            loss = F.cross_entropy(logits.transpose(1, 2), _padded(y, -100))
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1)
            optimizer.step()
        validation = score(model, prior, records["validation"])
        loss_value = validation["transformer"]["all"]["nll"]
        if loss_value < best_loss:
            best_loss, best_epoch = loss_value, epoch
            best_weights = {key: value.detach().clone() for key, value in model.state_dict().items()}
        if epoch - best_epoch >= 16:
            break

    model.load_state_dict(best_weights)
    report = {
        "parameters": sum(param.numel() for param in model.parameters()),
        "seed": seed,
        "best_epoch": best_epoch,
        "epochs_run": epoch,
        "corpus_sha256": hashlib.sha256(corpus.read_bytes()).hexdigest(),
        "splits": {
            name: {
                "records": len(rows),
                "sources": len({row.source for row in rows}),
                "groups": len({row.group for row in rows}),
            }
            for name, rows in records.items()
        },
        "validation": score(model, prior, records["validation"]),
        "test": score(model, prior, records["test"]),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"version": VERSION, "weights": best_weights}, out)
    out.with_suffix(".training.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
