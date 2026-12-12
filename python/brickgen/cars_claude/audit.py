"""Connection audit: which placed parts are not joined to the main body.

The native checker reports only a group count. This saves the current build to a
temporary LDraw file, reloads it to get the group of every part, and names the
tags and positions of every part outside the largest group. Call it after each
sub-assembly so a loose part is caught where it was placed, not at the end.
"""
from __future__ import annotations

import collections
import tempfile
from pathlib import Path

from ..bricklayer import BrickBuild


def loose_parts(b: BrickBuild) -> list[str]:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "audit.ldr"
        b.save_ldr(p)
        pieces = b.native.load_model(p)["pieces"]
    # load_model resets nothing in the live world; pieces come back in file order
    groups = collections.Counter(q["group"] for q in pieces)
    if len(groups) <= 1:
        return []
    main = groups.most_common(1)[0][0]
    out = []
    assert len(pieces) == len(b.bricks), (len(pieces), len(b.bricks))
    for q, ent in zip(pieces, b.bricks):
        assert q["part"].lower().removesuffix(".dat") == ent.part, (q["part"], ent.part)
        if q["group"] != main:
            c = ent.bbox_yup
            out.append(
                f"{ent.part}({ent.tag}) g{q['group']} x=[{c[0]/20:.1f},{c[3]/20:.1f}] "
                f"y=[{c[1]/8:.1f},{c[4]/8:.1f}] z=[{c[2]/20:.1f},{c[5]/20:.1f}]"
            )
    return out


def require_connected(b: BrickBuild, step: str) -> None:
    bad = loose_parts(b)
    if bad:
        raise RuntimeError(f"after '{step}': {len(bad)} loose parts:\n  " + "\n  ".join(bad[:30]))
