"""Style-gap test: train the placement comparator on synthetic booklet-style steps only, test it on real booklets.

The question: earlier comparators (train_comparator.py, _v2, the DINO head) learned from ~32 real booklets and did
not beat the hand-made gain. Does a large synthetic set close that gap?

data : a random build step of an official set model (OMR, every booklet/evaluation set excluded, see
       coordnet.datagen.eval_sets) drawn in a random booklet style (coordnet.render), then run through exactly the
       real pipeline (train_comparator.case_groups: registration, candidates, gain, patches). One group per new
       part: the true pose's patch and the top wrong ones by gain. Shards go to the external drive.
train: the same small CNN (booklet_mpd.solver.comparator.net) on synthetic groups only; every epoch reports
       top-1 on the REAL groups (.cache/booklet-mpd/comparator-data, never trained on here) next to the gain's.

    python/.venv/bin/python scripts/synth_comparator.py data --n 2000 --workers 6
    python/.venv/bin/python scripts/synth_comparator.py train --epochs 12
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))
OUT = Path(os.environ.get("SYNTH_COMPARATOR_OUT", Path("/Volumes/Shahzaib SS/BrickMotion-Synth/synth-comparator")))
REAL = ROOT / ".cache/booklet-mpd/comparator-data"
SHARD = 50          # samples (steps) per worker task / shard file

_STATE: dict = {}


def _init():
    from assembly_model.ldraw import load_library
    from coordnet.datagen import model_files
    _STATE["lib"] = load_library(str(ROOT / "public/ldraw"))
    from booklet_mpd.solver.dataset import audit_rows
    banned = set(audit_rows()) | {"21065", "40904"}        # every booklet set (audit list is newer than coordnet's)
    _STATE["files"] = [f for f in model_files() if f.parent.name.split("-")[0] not in banned]


PAPERS = [(214, 234, 246), (224, 238, 248), (255, 255, 255), (246, 246, 246), (232, 232, 232), (205, 222, 236)]


class _Palette(dict):
    def get(self, code, default=None):
        from booklet_mpd.solver.picture import colour_rgb
        return colour_rgb(int(code))


def _booklet_palette(R):
    """Draw with the solver's booklet palette (picture.colour_rgb) instead of LDConfig colours."""
    if not getattr(R, "_booklet_palette", False):
        R.colour_table = lambda: _Palette()
        R._booklet_palette = True


def booklet_style(rng, nrng):
    """coordnet's random style, pulled toward modern booklets: pale blue / white paper, thinner softer lines."""
    from dataclasses import replace
    from coordnet import render as R
    s = R.Style.random(nrng)
    if rng.random() < 0.75:
        paper = tuple(int(np.clip(v + rng.randint(-8, 8), 0, 255)) for v in rng.choice(PAPERS))
        s = replace(s, paper=paper)
    _booklet_palette(R)
    # modern booklets print saturated colours (coordnet's default chroma 0.3 is the old near-neutral look)
    return replace(s, chroma=rng.uniform(0.85, 1.1), gain=rng.uniform(0.95, 1.08), white=rng.uniform(0.96, 1.0),
                   line_px=rng.uniform(0.6, 1.4), blur=rng.choice([0.0, 0.3, 0.5, 0.8]),
                   dark_line=tuple(int(v) for v in nrng.integers(10, 70, 3)))


def _frame(R, cam, centre, parts, pad):
    """(camera shifted so the model sits pad px inside, W, H), or None when the picture would be too big."""
    from coordnet.camera import project
    cam = cam.with_(cx=0.0, cy=0.0)
    uv, _ = project(cam, centre, R.scene(parts)[0].reshape(-1, 3))
    lo, hi = uv.min(0), uv.max(0)
    W, H = int(np.ceil(hi[0] - lo[0])) + 2 * pad, int(np.ceil(hi[1] - lo[1])) + 2 * pad
    if W > 640 or H > 640:
        return None
    return cam.with_(cx=pad - lo[0], cy=pad - lo[1]), W, H


def _new_visibility(R, framed, centre, base, new) -> float:
    """Mean over the new parts of (pixels visible in the step model) / (pixels drawn alone)."""
    cam, W, H = framed
    tris, tp = R.scene(base + new)
    seen = R.gbuffer(tris, tp, cam, centre, W, H, 1).part
    out = []
    for j in range(len(new)):
        k = len(base) + j
        alone = R.gbuffer(tris[tp == k], tp[tp == k], cam, centre, W, H, 1).part >= 0
        out.append(float((seen == k).sum()) / max(1.0, float(alone.sum())))
    return float(np.mean(out)) if out else 0.0


def synth_case(seed: int, given=None, plain_camera: bool = False):
    """A synthetic step drawn like a booklet picture, shaped like dataset.Case. None if no step fits.
    given=(label, base, new) draws those parts instead of a random OMR step (diagnostics only)."""
    import random
    from coordnet import render as R
    from coordnet.datagen import pick_step, sample_camera
    from booklet_mpd.viewfit import BOOKLET_SCALE
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    if given is None:
        got = pick_step(rng, _STATE["files"])
        if got is None:
            return None
        f, step, base, new = got
        label = f"{f.parent.name}/{f.name}#{step}"
    else:
        label, base, new = given
    parts = base + new
    cam, centre = sample_camera(rng, parts, 512, 512)
    if rng.random() < 0.6:
        cam = cam.with_(eye=0.0)            # booklets are close to orthographic
    # real booklet pictures (dataset.cases) are drawn at ~1.13 px/LDU, ~130 x 200 px: match that scale
    cam = cam.with_(scale=rng.uniform(0.95, 1.35), roll=rng.gauss(0, 1.0), turned=False)
    # the booklet designer turns the model so the new parts show: of a few 3/4 views from above, keep the one
    # where the new parts are most visible (now and then a random one, as booklets sometimes hide a part)
    pitch = rng.uniform(22, 40)
    views = [cam.with_(yaw=sgn * rng.uniform(25, 55) + base_yaw, pitch=pitch)
             for base_yaw in (0, 180) for sgn in (1, -1)]
    if plain_camera:
        views = views[:2]
    framed = [v for v in (_frame(R, v, centre, parts, rng.randint(6, 16)) for v in views) if v is not None]
    if not framed:
        return None
    if rng.random() < 0.85:
        framed.sort(key=lambda v: -_new_visibility(R, v, centre, base, new))
    cam, W, H = framed[0] if rng.random() < 0.85 else rng.choice(framed)
    newset = set(range(len(base), len(parts)))
    pic = R.render(parts, newset, cam, centre, W, H, booklet_style(rng, nrng), ss=2, rng=nrng,
                   red=False)                # real booklet pictures carry no red new-part rim
    rgb = pic.picture
    if rng.random() < 0.8:                  # real pictures are embedded JPEGs
        import cv2
        ok, enc = cv2.imencode(".jpg", rgb[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, rng.randint(55, 92)])
        rgb = np.ascontiguousarray(cv2.imdecode(enc, cv2.IMREAD_COLOR)[:, :, ::-1])
    return SimpleNamespace(visible=base, added=new, rgb=rgb, pts_per_px=BOOKLET_SCALE / cam.scale,
                           source=label)


def _shard(task):
    k, seeds = task
    from train_comparator import case_groups
    path = OUT / f"shard-{k:05d}.npz"
    if path.exists():
        return f"shard {k}: exists"
    t = time.time()
    X, group, label, gain, rank, src = [], [], [], [], [], []
    g = 0
    for seed in seeds:
        try:
            case = synth_case(seed)
            groups = case_groups(_STATE["lib"], case) if case is not None else []
        except Exception:
            continue
        for grp in groups:
            X.append(grp["X"]); label.append(grp["label"]); gain.append(grp["gain"])
            group.append(np.full(len(grp["X"]), g)); rank.append(grp["rank"]); src.append(case.source)
            g += 1
    if not X:
        return f"shard {k}: empty"
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, X=np.concatenate(X), group=np.concatenate(group), label=np.concatenate(label),
                        gain=np.concatenate(gain), rank=np.array(rank), source=np.array(src))
    tmp.rename(path)
    top1 = float(np.mean(np.array(rank) == 0))
    return f"shard {k}: {g} parts from {len(seeds)} steps, gain top-1 {top1:.2f}, {time.time() - t:.0f}s"


def data(n: int, workers: int, seed0: int):
    import concurrent.futures
    OUT.mkdir(parents=True, exist_ok=True)
    tasks = [(k, list(range(seed0 + k * SHARD, seed0 + (k + 1) * SHARD))) for k in range((n + SHARD - 1) // SHARD)]
    tasks = [t for t in tasks if not (OUT / f"shard-{t[0]:05d}.npz").exists()]
    print(f"{len(tasks)} shards to make -> {OUT}", flush=True)
    print(f"::progress 0/{len(tasks)}", flush=True)
    with concurrent.futures.ProcessPoolExecutor(workers, initializer=_init) as pool:
        for i, line in enumerate(pool.map(_shard, tasks)):
            print(line, flush=True)
            print(f"::progress {i + 1}/{len(tasks)}", flush=True)


def _load(files):
    xs, gs, ls, gains, off = [], [], [], [], 0
    for f in files:
        try:
            d = np.load(f)
            x, lab, gn, grp = d["X"], d["label"], d["gain"], d["group"]
        except ValueError:                  # a few real files hold object arrays (empty sets): skip them
            print(f"skipped {f.name}", flush=True)
            continue
        if not len(x):
            continue
        xs.append(x); ls.append(lab); gains.append(gn)
        gs.append(grp + off)
        off += int(grp.max()) + 1
    if not xs:
        return None
    return np.concatenate(xs), np.concatenate(gs), np.concatenate(ls), np.concatenate(gains)


def _fit(model, data, epochs: int, lr: float, rng, device, tag: str, report=None):
    """Listwise softmax over each part's group (true pose = target), cosine LR decay, last weights kept."""
    import torch
    X, G, L, _ = data
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    groups = np.unique(G)
    index = {g: np.nonzero(G == g)[0] for g in groups}
    steps = epochs * ((len(groups) + 31) // 32)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, max(1, steps))
    model.train()
    for epoch in range(epochs):
        rng.shuffle(groups)
        total = 0.0
        for i in range(0, len(groups), 32):
            batch = [index[g] for g in groups[i:i + 32]]
            x = torch.from_numpy(X[np.concatenate(batch)].astype(np.float32) / 255.0)
            if rng.random() < 0.5:
                x = torch.flip(x, dims=[3])
            out = model(x.to(device)).squeeze(-1)
            loss, k = 0.0, 0
            for b in batch:
                target = torch.tensor(int(np.argmax(L[b])), device=device)
                loss = loss + torch.nn.functional.cross_entropy(out[k:k + len(b)][None], target[None])
                k += len(b)
            loss = loss / len(batch)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            total += float(loss.detach()) * len(batch)
        line = f"  {tag} epoch {epoch}: loss {total / len(groups):.3f}"
        if report:
            line += " | " + report()
        print(line, flush=True)
    model.eval()
    return model


def _scores(model, Xs, device):
    import torch
    out = []
    with torch.no_grad():
        for i in range(0, len(Xs), 512):
            out.append(model(torch.from_numpy(Xs[i:i + 512].astype(np.float32) / 255.0).to(device)).squeeze(-1).cpu().numpy())
    return np.concatenate(out)


def _combined(logits, G, gains, w):
    """How place.py would use it: gain + w * (gain spread over the group) * logit."""
    out = gains.astype(float).copy()
    for g in np.unique(G):
        m = G == g
        spread = float(np.std(gains[m])) or 1.0
        out[m] = gains[m] + w * spread * logits[m]
    return out


def train(epochs: int, seed: int = 0, ft_epochs: int = 6):
    """Three arms on the same held-out real booklets (train_comparator.EVAL, never trained on):
    A synthetic only; B real train booklets only; C synthetic, then fine-tuned on the real train booklets.
    Each: standalone top-1, and gain + w*logit with w picked on real validation booklets (also never trained on)."""
    import torch
    from booklet_mpd.solver.comparator import net
    from train_comparator import EVAL, _top1
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    shards = sorted(f for f in OUT.glob("shard-*.npz") if ".tmp" not in f.name and not f.name.startswith("._"))
    syn = _load([f for f in shards if f not in shards[::10]])
    syn_val = _load(shards[::10])
    real_files = sorted(f for f in REAL.glob("*.npz") if not f.name.startswith("._"))
    pool = [f for f in real_files if f.stem not in EVAL]
    real_val_files = pool[::6]
    real_tr = _load([f for f in pool if f not in real_val_files])
    real_val = _load(real_val_files)
    test = _load([f for f in real_files if f.stem in EVAL])
    n = lambda d: len(np.unique(d[1])) if d is not None else 0
    print(f"parts: synthetic train {n(syn)} / val {n(syn_val)}; real train {n(real_tr)} ({len(pool) - len(real_val_files)} "
          f"booklets) / val {n(real_val)} ({len(real_val_files)}); test {n(test)} ({sorted(EVAL)}); device {device}", flush=True)
    base, _ = _top1(test[3], test[1], test[2])
    print(f"hand-made gain on test: top-1 {base:.3f}", flush=True)

    def evaluate(name, model):
        lt = _scores(model, test[0], device)
        alone, _ = _top1(lt, test[1], test[2])
        lv = _scores(model, real_val[0], device)
        best = max((_top1(_combined(lv, real_val[1], real_val[3], w), real_val[1], real_val[2])[0], -w, w)
                   for w in (0.0, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0))
        w = best[2]
        comb, _ = _top1(_combined(lt, test[1], test[3], w), test[1], test[2])
        print(f"RESULT {name}: net alone {alone:.3f} | gain+net (w={w} from real val) {comb:.3f} | gain {base:.3f}", flush=True)
        return dict(alone=alone, combined=comb, w=w)

    results = {}
    syn_report = lambda m: (lambda: "synthetic-val {:.3f} | real-val {:.3f}".format(
        _top1(_scores(m, syn_val[0], device), syn_val[1], syn_val[2])[0],
        _top1(_scores(m, real_val[0], device), real_val[1], real_val[2])[0]))
    print("A: synthetic only", flush=True)
    a = net().to(device)
    _fit(a, syn, epochs, 2e-3, rng, device, "A", syn_report(a))
    results["A synthetic"] = evaluate("A synthetic only", a)
    torch.save({k: v.cpu() for k, v in a.state_dict().items()}, OUT / "arm-A.pt")
    print("B: real only", flush=True)
    b = net().to(device)
    _fit(b, real_tr, epochs, 2e-3, rng, device, "B")
    results["B real"] = evaluate("B real only", b)
    print("C: synthetic, then real", flush=True)
    _fit(a, real_tr, ft_epochs, 5e-4, rng, device, "C")
    results["C synthetic+real"] = evaluate("C synthetic then real", a)
    torch.save({k: v.cpu() for k, v in a.state_dict().items()}, OUT / "arm-C.pt")
    import json
    (OUT / "results.json").write_text(json.dumps(dict(gain=base, **results), indent=1))
    print("saved", OUT / "results.json")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["data", "train", "one"])
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1_000_000)
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--ft-epochs", type=int, default=6)
    a = ap.parse_args()
    if a.mode == "data":
        data(a.n, a.workers, a.seed)
    elif a.mode == "train":
        train(a.epochs, ft_epochs=a.ft_epochs)
    else:                                   # smoke test: one synthetic step, saved picture + group summary
        import cv2
        from train_comparator import case_groups
        _init()
        t = time.time()
        case = synth_case(a.seed)
        OUT.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(OUT / "one.png"), cv2.cvtColor(case.rgb, cv2.COLOR_RGB2BGR))
        groups = case_groups(_STATE["lib"], case)
        print(case.source, "px/LDU", round(0.815 / case.pts_per_px, 2), "parts", len(case.added),
              "groups", len(groups), "ranks", [g["rank"] for g in groups], f"{time.time() - t:.1f}s")


if __name__ == "__main__":
    main()
