"""A causal Transformer over façade design tokens.

The prefix can contain any subset of observed or user-pinned fields. A typed
query token asks the model to predict a value for one remaining field.
"""
from __future__ import annotations

from collections import Counter
import itertools
import math
from pathlib import Path
import random

import torch
from torch import nn

from .language import FIELDS, INPUT_VOCAB, PAD_ID, QUERY_IDS, VALUE_IDS, VALUE_TOKENS, Program, validate_program

VERSION = 1
FIELD_VALUES = {
    field: torch.tensor([VALUE_IDS[field, value] for value in values])
    for field, values in FIELDS.items()
}


class DesignLM(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        width = 48
        self.embedding = nn.Embedding(INPUT_VOCAB, width, padding_idx=PAD_ID)
        self.position = nn.Embedding(2 * len(FIELDS), width)
        self.blocks = nn.TransformerEncoder(
            nn.TransformerEncoderLayer(
                width, nhead=4, dim_feedforward=96, dropout=0.1, activation="gelu",
                batch_first=True, norm_first=True,
            ),
            num_layers=2,
            norm=nn.LayerNorm(width),
            enable_nested_tensor=False,
        )
        self.output = nn.Linear(width, len(VALUE_IDS))
        allowed = torch.zeros(INPUT_VOCAB, len(VALUE_IDS), dtype=torch.bool)
        for field, values in FIELD_VALUES.items():
            allowed[QUERY_IDS[field], values] = True
        allowed[:len(VALUE_IDS)] = True
        allowed[PAD_ID] = True
        self.register_buffer("allowed", allowed, persistent=False)

    def forward(self, tokens: torch.Tensor) -> torch.Tensor:
        positions = torch.arange(tokens.shape[1], device=tokens.device)
        causal = positions[None, :] > positions[:, None]
        encoded = self.blocks(self.embedding(tokens) + self.position(positions), mask=causal)
        logits = self.output(encoded)
        return logits.masked_fill(~self.allowed[tokens], -torch.inf)


class CountPrior:
    """Smoothed global and pair-conditioned frequency baselines."""
    def __init__(self, programs: list[Program]) -> None:
        self.counts = Counter()
        self.pairs = Counter()
        for program in programs:
            values = [(field, program[field]) for field in FIELDS if field in program]
            self.counts.update(values)
            self.pairs.update(itertools.permutations(values, 2))

    def distribution(self, field: str, known: Program, *, conditional: bool) -> torch.Tensor:
        tokens = [(field, value) for value in FIELDS[field]]
        base = torch.tensor([self.counts[token] + 0.5 for token in tokens])
        base /= base.sum()
        if not known or not conditional:
            return base
        evidence = []
        for item in known.items():
            counts = torch.tensor([self.pairs[item, token] for token in tokens])
            if counts.sum() > 0:
                evidence.append((counts + base * 8) / (counts.sum() + 8))
        return torch.stack([base, *evidence]).mean(0)


def _query(known: Program, field: str) -> list[int]:
    return [VALUE_IDS[item] for item in known.items()] + [QUERY_IDS[field]]


def training_example(program: Program, rng: random.Random) -> tuple[list[int], list[int]]:
    fields = list(program)
    rng.shuffle(fields)
    prefix_count = rng.randrange(len(fields))
    tokens = [VALUE_IDS[field, program[field]] for field in fields[:prefix_count]]
    targets = [-100] * len(tokens)
    for field in fields[prefix_count:]:
        value = VALUE_IDS[field, program[field]]
        tokens.extend([QUERY_IDS[field], value])
        targets.extend([value, -100])
    return tokens[:-1], targets[:-1]


def sample(model: DesignLM, conditions: Program, seed: int, temperature: float = 0.9) -> Program:
    validate_program(conditions)
    if not math.isfinite(temperature) or temperature <= 0:
        raise ValueError("Temperature must be positive and finite.")
    # Keep the interleaved query/value stream used to train autoregressive completion.
    model.eval()
    result = {key: conditions[key] for key in FIELDS if key in conditions}
    tokens = [VALUE_IDS[item] for item in result.items()]
    rng = torch.Generator().manual_seed(seed)
    with torch.inference_mode():
        for field in FIELDS:
            if field in result:
                continue
            tokens.append(QUERY_IDS[field])
            logits = model(torch.tensor([tokens]))[0, -1]
            candidates = FIELD_VALUES[field]
            weights = (logits[candidates] / temperature).softmax(0)
            choice = int(torch.multinomial(weights, 1, generator=rng))
            token = int(candidates[choice])
            result[field] = VALUE_TOKENS[token][1]
            tokens.append(token)
    return {field: result[field] for field in FIELDS}


def load_model(path: Path) -> DesignLM:
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    if checkpoint["version"] != VERSION:
        raise ValueError(f"Unsupported façade model checkpoint version {checkpoint['version']}.")
    model = DesignLM()
    model.load_state_dict(checkpoint["weights"])
    return model.eval()
