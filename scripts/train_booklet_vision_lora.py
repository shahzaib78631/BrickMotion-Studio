"""Train a DINOv2 LoRA to rerank cached whole-step booklet layouts.

The frozen prefix is computed once, then only a low-rank update to the last
block's attention projection is fitted. This experiment uses a separate split
of eligible development booklets and leaves the project's reserved sets alone.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import file_digest
import json
from pathlib import Path
import sys

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

IMAGE_SIZE = 112
SEED = 42


@dataclass
class Group:
    set_number: str
    identifier: int
    images: np.ndarray | None     # One panel followed by the candidate renders.
    weights: torch.Tensor         # One spatial weight map per candidate.
    geometry: np.ndarray
    target: int
    tokens: torch.Tensor | None = None


class LoRALinear(nn.Module):
    def __init__(self, base: nn.Linear, rank: int):
        super().__init__()
        self.base = base
        self.down = nn.Linear(base.in_features, rank, bias=False)
        self.up = nn.Linear(rank, base.out_features, bias=False)
        nn.init.zeros_(self.up.weight)

    def forward(self, x):
        return self.base(x) + self.up(self.down(x))


def split_files(directory):
    from booklet_mpd.protocol import CONTAMINATED, tuning_sets
    from booklet_mpd.solver.dataset import grades

    eligible = set(tuning_sets(grades())) - CONTAMINATED.keys()
    files = sorted(path for path in directory.glob("[0-9]*.npz") if path.stem in eligible)
    if len(files) < 12:
        raise ValueError("Need at least 12 eligible cached booklets for the three-way split")
    return {
        "train": [path for index, path in enumerate(files) if index % 6 >= 2],
        "selection": files[1::6],
        "evaluation": files[::6],
    }


def load_groups(files, cap):
    rng = np.random.default_rng(SEED)
    groups = []
    for path in files:
        with np.load(path, allow_pickle=False) as data:
            crops, gids, labels, scores, kinds = (data[key] for key in ("X", "group", "label", "score", "kind"))
        per_set = []
        for gid in np.unique(gids):
            rows = np.flatnonzero(gids == gid)
            if len(rows) < 2 or np.any(kinds[rows] != 0) or labels[rows].sum() != 1:
                continue
            rows = rng.permutation(rows)
            sample = crops[rows]
            if not np.all(sample[:, :3] == sample[0, :3]):
                raise ValueError(f"{path.stem}/{gid}: candidates do not share one booklet panel")
            images = np.concatenate((sample[:1, :3], sample[:, 3:6]))
            mask = torch.from_numpy(sample[:, 6:7]).float().div_(255)
            weights = F.adaptive_avg_pool2d(mask, IMAGE_SIZE // 14).flatten(1).add_(0.1)
            weights = weights / weights.sum(dim=1, keepdim=True)
            per_set.append(Group(path.stem, int(gid), images, weights, scores[rows], int(labels[rows].argmax())))
        if not per_set:
            raise ValueError(f"{path.stem}: no eligible whole-step groups")
        groups.extend(per_set[index] for index in rng.permutation(len(per_set))[:cap])
    return groups


def load_backbone(hub, weights, device):
    model = torch.hub.load(str(hub.resolve()), "dinov2_vits14", source="local", pretrained=False)
    model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True), strict=True)
    return model.requires_grad_(False).eval().to(device)


def batches(groups, size):
    for i in range(0, len(groups), size):
        yield groups[i:i + size]


@torch.no_grad()
def encode(groups, model, device):
    mean = torch.tensor([0.485, 0.456, 0.406], device=device)[None, :, None, None]
    std = torch.tensor([0.229, 0.224, 0.225], device=device)[None, :, None, None]
    for batch in batches(groups, 4):
        sizes = [len(group.images) for group in batch]
        images = torch.from_numpy(np.concatenate([group.images for group in batch])).to(device).float().div_(255)
        images = F.interpolate(images, size=(IMAGE_SIZE, IMAGE_SIZE), mode="bilinear", align_corners=False)
        tokens = model.prepare_tokens_with_masks((images - mean) / std)
        for block in model.blocks[:-1]:
            tokens = block(tokens)
        for group, cached in zip(batch, tokens.to(dtype=torch.float16, device="cpu").split(sizes), strict=True):
            group.tokens = cached
            group.images = None


def logits(groups, model, device):
    features = torch.cat([group.tokens for group in groups]).to(device=device, dtype=torch.float32)
    features = F.normalize(model.norm(model.blocks[-1](features))[:, 1:], dim=-1)
    chunks = features.split([len(group.geometry) + 1 for group in groups])
    return [
        ((chunk[0] * chunk[1:]).sum(-1) * group.weights.to(device)).sum(-1)
        for chunk, group in zip(chunks, groups, strict=True)
    ]


@torch.no_grad()
def predict(groups, model, device):
    return [int(scores.argmax()) for batch in batches(groups, 4) for scores in logits(batch, model, device)]


def matches(groups, choices):
    return sum(group.target == choice for group, choice in zip(groups, choices, strict=True))


def adapter_state(adapter):
    return {name: tensor.detach().cpu().clone() for name, tensor in adapter.state_dict().items()
            if name in {"up.weight", "down.weight"}}


def train(args):
    torch.set_num_threads(args.threads)
    torch.manual_seed(SEED)
    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    files = split_files(args.data)
    groups = {split: load_groups(paths, args.groups_per_set) for split, paths in files.items()}
    print(f"{device}: " + ", ".join(f"{name}={len(rows)} groups" for name, rows in groups.items()), flush=True)
    model = load_backbone(args.hub, args.weights, device)
    train_groups, selection, evaluation = (groups[name] for name in ("train", "selection", "evaluation"))
    for name, rows in (("train", train_groups), ("selection", selection)):
        encode(rows, model, device)
        print(f"Encoded {name}", flush=True)
    frozen_choices = predict(selection, model, device)
    frozen_selection = matches(selection, frozen_choices)
    attention = model.blocks[-1].attn
    adapter = LoRALinear(attention.qkv, args.rank).to(device)
    attention.qkv = adapter
    if predict(selection, model, device) != frozen_choices:
        raise AssertionError("A zero-initialized adapter changed the frozen baseline")
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=2e-3)
    rng = np.random.default_rng(SEED)
    best, best_epoch, history = -1, None, []
    for epoch in range(1, args.epochs + 1):
        order = [train_groups[i] for i in rng.permutation(len(train_groups))]
        losses = []
        for batch in batches(order, 4):
            optimizer.zero_grad(set_to_none=True)
            scores = logits(batch, model, device)
            loss = torch.stack([
                torch.logsumexp(score * 20, dim=0) - score[group.target] * 20
                for score, group in zip(scores, batch, strict=True)
            ]).mean()
            loss.backward()
            optimizer.step()
            losses.append(float(loss.detach()))
        count = matches(selection, predict(selection, model, device))
        history.append({"epoch": epoch, "loss": float(np.mean(losses)), "selection_exact": count})
        print(f"Epoch {epoch}: loss {np.mean(losses):.3f}, selection {count}/{len(selection)}", flush=True)
        if count > best:
            best, best_epoch, checkpoint = count, epoch, adapter_state(adapter)

    # Model selection is finished before encoding or scoring evaluation images.
    attention.qkv = adapter.base
    encode(evaluation, model, device)
    frozen = predict(evaluation, model, device)
    adapter.load_state_dict(checkpoint, strict=False)
    attention.qkv = adapter
    trained = predict(evaluation, model, device)
    choices = {
        "geometry": [int(group.geometry.argmax()) for group in evaluation],
        "frozen": frozen,
        "lora": trained,
    }
    with args.weights.open("rb") as weights:
        weights_sha256 = file_digest(weights, "sha256").hexdigest()
    meta = {
        "backbone": "dinov2_vits14", "backbone_sha256": weights_sha256,
        "target": "blocks.11.attn.qkv", "rank": args.rank, "image_size": IMAGE_SIZE,
        "seed": SEED, "selected_epoch": best_epoch,
    }
    report = {
        **meta,
        "scope": "Reference-camera, reviewed-prior candidate ranking on the development corpus",
        "sets": {name: [p.stem for p in paths] for name, paths in files.items()},
        "groups": {name: len(rows) for name, rows in groups.items()},
        "trainable_parameters": sum(p.numel() for p in params),
        "selection_frozen_exact": frozen_selection, "history": history,
        "evaluation_exact": {name: matches(evaluation, picks) for name, picks in choices.items()},
        "evaluation_rows": [
            {"set": group.set_number, "group": group.identifier, "target": group.target,
             **{name: picks[i] for name, picks in choices.items()}}
            for i, group in enumerate(evaluation)
        ],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    torch.save({"meta": meta, "state_dict": checkpoint}, args.out / "adapter.pt")
    (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Evaluation / {len(evaluation)}: {report['evaluation_exact']}", flush=True)


def predict_replay(args):
    """Score the exported full-panel shortlist without opening its answer key."""
    import cv2

    from booklet_mpd.solver.vision_prior import _square_pad_crop

    torch.set_num_threads(args.threads)
    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    meta = checkpoint["meta"]
    with args.weights.open("rb") as weights:
        weights_sha256 = file_digest(weights, "sha256").hexdigest()
    if meta["backbone_sha256"] != weights_sha256 or meta["image_size"] != IMAGE_SIZE:
        raise ValueError("Checkpoint does not match the backbone or image preprocessing")
    manifest = json.loads((args.replay / "inputs.json").read_text())
    groups = []
    for example in manifest:
        names = [example["images"]["panel"], example["images"]["proposal"]]
        names.extend(candidate["image"] for candidate in example["candidates"])
        images = []
        for name in names:
            image = cv2.imread(str(args.replay / name))
            if image is None:
                raise ValueError(f"Missing replay image {name}")
            h, w = image.shape[:2]
            square, _ = _square_pad_crop(image[:, :, ::-1], (0, 0, h, w), (255, 255, 255))
            images.append(square.transpose(2, 0, 1))
        n = len(images) - 1
        patch_count = (IMAGE_SIZE // 14) ** 2
        weights = torch.full((n, patch_count), 1 / patch_count)
        groups.append(Group("", 0, np.stack(images), weights, np.zeros(n), -1))

    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    model = load_backbone(args.hub, args.weights, device)
    encode(groups, model, device)
    frozen = predict(groups, model, device)
    attention = model.blocks[-1].attn
    adapter = LoRALinear(attention.qkv, meta["rank"]).to(device)
    for name in ("up", "down"):
        getattr(adapter, name).load_state_dict({"weight": checkpoint["state_dict"][f"{name}.weight"]})
    attention.qkv = adapter
    trained = predict(groups, model, device)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, picks in (("frozen", frozen), ("lora", trained)):
        actions = {}
        for example, index in zip(manifest, picks, strict=True):
            actions[example["id"]] = (
                {"action": "choose", "candidate": example["candidates"][index - 1]["id"]}
                if index else {"action": "accept"}
            )
        (args.out / f"{name}-predictions.json").write_text(json.dumps(actions, indent=2) + "\n")


def main():
    hub = Path(torch.hub.get_dir())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / ".cache/booklet-mpd/layout-comparator-data")
    parser.add_argument("--hub", type=Path, default=hub / "facebookresearch_dinov2_main")
    parser.add_argument("--weights", type=Path, default=hub / "checkpoints/dinov2_vits14_pretrain.pth")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--rank", type=int, default=8)
    parser.add_argument("--groups-per-set", type=int, default=24)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--replay", type=Path, help="Score a full-panel replay instead of training")
    parser.add_argument("--checkpoint", type=Path, help="Trained adapter for --replay")
    args = parser.parse_args()
    if min(args.epochs, args.rank, args.groups_per_set, args.threads) < 1:
        parser.error("epochs, rank, groups-per-set, and threads must be positive")
    if bool(args.replay) != bool(args.checkpoint):
        parser.error("--replay and --checkpoint must be given together")
    if args.replay:
        predict_replay(args)
    else:
        train(args)


if __name__ == "__main__":
    main()
