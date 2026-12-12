"""Train a softmax numeral reader using only variants A and B from LEGO Art 31199."""
import argparse
from pathlib import Path
import sys

import numpy as np
import pymupdf
import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from booklet_mpd.art_digits import WEIGHTS, glyph, raster


def samples(page):
    rgb = raster(page)
    cells = [(left,top,right,bottom,int(word)) for left,top,right,bottom,word,*_ in page.get_text("words")
             if word.isdigit() and 1 <= int(word) <= 15 and 140 < left < 515 and 60 < top < 425]
    if len(cells) not in (248, 256):
        raise ValueError(f"Unexpected chart on page {page.number+1}")
    legend = [(l,t,r,b,int(word)) for l,t,r,b,word,*_ in page.get_text("words")
              if word.isdigit() and 85 < l < 103 and 1 <= int(word) <= 15]
    if {cell[-1] for cell in legend} != set(range(1, 16)):
        raise ValueError("Incomplete training legend")
    cells.extend(legend)
    # Use geometric cell centres at inference. The training word bounding boxes
    # sit slightly lower than the centres of the printed circles.
    x = np.stack([glyph(rgb,(l+r)/2,(t+b)/2-.5) for l,t,r,b,n in cells])
    return x, np.array([n-1 for l,t,r,b,n in cells])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, default=WEIGHTS)
    args = parser.parse_args()
    torch.manual_seed(42)
    torch.set_num_threads(2)
    with pymupdf.open(args.pdf) as doc:
        if "31199" not in doc[0].get_text():
            parser.error("Training requires the Iron Man 31199 booklet")
        pages = [n + offset for offset in (0,26) for n in (19,21,23,27,29,31,35,37,39)]
        data = [samples(doc[n-1]) for n in pages]
    x = torch.from_numpy(np.concatenate([a for a,b in data]))
    y = torch.from_numpy(np.concatenate([b for a,b in data]))
    class_weights = torch.bincount(y, minlength=15).float().clamp_min(1).rsqrt()
    model = nn.Linear(210, 15)
    opt = torch.optim.AdamW(model.parameters(), lr=.015)
    for _ in range(35):
        for idx in torch.randperm(len(y)).split(192):
            shifts = torch.randint(-1, 2, (2,)).tolist()
            logits = model(torch.roll(x[idx], shifts, dims=(1,2)).flatten(1))
            loss = nn.functional.cross_entropy(logits, y[idx], weight=class_weights)
            opt.zero_grad()
            loss.backward()
            opt.step()
    np.savez_compressed(args.out, w=model.weight.detach().numpy().T, b=model.bias.detach().numpy())
    print(f"Trained on {len(x)} glyphs from pages {pages}")


if __name__ == "__main__":
    main()
