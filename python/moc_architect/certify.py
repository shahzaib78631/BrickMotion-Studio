"""Native Physical Certification, Assembly Sequence Replay (`bm plan`) & BrickLink XML BOM Export."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
from typing import Any
from xml.etree import ElementTree as ET

from brickgen.native import ROOT
from brickgen.part_knowledge import part_id

from .skeleton import BrickWorld

BM_BIN = ROOT / "native/build/tools/bm/bm"
LDRAW_DIR = ROOT / "public/ldraw"


@dataclass
class CertificationReport:
    pieces: int
    overlaps: int
    groups: int
    stands: bool
    margin_ldu: float
    snot_ratio: float
    smooth_ratio: float
    distinct_parts: int
    human_motifs_grafted: int = 0
    grafted_sources: list[str] = field(default_factory=list)
    assembly_complete: bool = False
    assembly_moves: int = 0
    assembly_certified: int = 0
    assembly_flagged: int = 0
    blocking_witness: list[dict[str, Any]] = field(default_factory=list)
    physical_ok: bool = False
    full_certified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "pieces": self.pieces,
            "overlaps": self.overlaps,
            "groups": self.groups,
            "stands": self.stands,
            "margin_ldu": round(self.margin_ldu, 2),
            "snot_ratio": round(self.snot_ratio, 3),
            "smooth_ratio": round(self.smooth_ratio, 3),
            "distinct_parts": self.distinct_parts,
            "human_motifs_grafted": self.human_motifs_grafted,
            "grafted_sources": self.grafted_sources[:8],
            "assembly_complete": self.assembly_complete,
            "assembly_moves": self.assembly_moves,
            "assembly_certified": self.assembly_certified,
            "assembly_flagged": self.assembly_flagged,
            "blocking_witness": self.blocking_witness[:6],
            "physical_ok": self.physical_ok,
            "full_certified": self.full_certified,
        }


def compute_craft_stats(world: BrickWorld) -> tuple[float, float, int]:
    """Return (snot_ratio, smooth_ratio, distinct_parts) from live BrickWorld geometry."""
    if not world.bricks:
        return 0.0, 0.0, 0
    from .catalog import SCULPT_BY_ID
    snot = 0
    smooth = 0
    parts = set()
    for b in world.bricks:
        parts.add(b.part)
        y_ax = b.matrix[:3, 1]
        c = abs(float(y_ax[1]) / max(float((y_ax @ y_ax) ** 0.5), 1e-9))
        if c < 0.95:
            snot += 1
        spec = SCULPT_BY_ID.get(b.part)
        if spec is not None and spec.smooth:
            smooth += 1
    n = len(world.bricks)
    return snot / n, smooth / n, len(parts)


def export_bricklink_xml(world: BrickWorld, out_xml: Path) -> Path:
    """Export a standard BrickLink Wanted List XML BOM."""
    counts = Counter((part_id(b.part), int(b.color)) for b in world.bricks)
    inv = ET.Element("INVENTORY")
    for (pid, col), qty in sorted(counts.items()):
        item = ET.SubElement(inv, "ITEM")
        ET.SubElement(item, "ITEMTYPE").text = "P"
        ET.SubElement(item, "ITEMID").text = pid
        ET.SubElement(item, "COLOR").text = str(col)
        ET.SubElement(item, "MINQTY").text = str(qty)
    out_xml.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(inv).write(out_xml, encoding="utf-8", xml_declaration=True)
    return out_xml


def certify_world(
    world: BrickWorld,
    out_dir: Path,
    model_name: str = "model",
    run_assembly_plan: bool = True,
) -> tuple[CertificationReport, Path]:
    """Run hard `libbmcore` physical checks + optional full `bm plan` assembly certification."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ldr_path = world.export_ldr(out_dir / f"{model_name}.ldr", title=model_name)
    export_bricklink_xml(world, out_dir / f"{model_name}_bom.xml")

    chk = world.check()
    snot_r, smooth_r, distinct = compute_craft_stats(world)
    phys_ok = bool(chk.pieces > 0 and chk.overlaps == 0 and chk.groups == 1 and chk.stands)

    grafted_srcs = list(dict.fromkeys(g.get("source", "") for g in getattr(world, "grafted_motifs", []) if g.get("source")))
    rep = CertificationReport(
        pieces=chk.pieces,
        overlaps=chk.overlaps,
        groups=chk.groups,
        stands=bool(chk.stands),
        margin_ldu=float(chk.margin),
        snot_ratio=snot_r,
        smooth_ratio=smooth_r,
        distinct_parts=distinct,
        human_motifs_grafted=len(getattr(world, "grafted_motifs", [])),
        grafted_sources=grafted_srcs,
        physical_ok=phys_ok,
    )

    if run_assembly_plan and BM_BIN.exists() and chk.pieces > 0:
        plan_json = out_dir / f"{model_name}_plan.json"
        env = {**os.environ, "BM_LDRAW_DIR": str(LDRAW_DIR)}
        for order in ("reverse", "forward"):
            try:
                proc = subprocess.run(
                    [
                        str(BM_BIN), "plan", str(ldr_path),
                        "--out", str(plan_json),
                        "--order", order,
                        "--no-studio",
                        "--threads", "4",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    env=env,
                )
            except subprocess.TimeoutExpired:
                continue
            if proc.returncode == 0 and plan_json.exists():
                data = json.loads(plan_json.read_text())
                cert = data.get("certificate", {})
                moves = int(cert.get("moves", 0))
                certified = int(cert.get("certified", 0))
                flagged = int(cert.get("flagged", 0))
                complete = bool(data.get("complete", False)) and moves > 0 and moves == certified and flagged == 0
                if complete or certified > rep.assembly_certified:
                    rep.assembly_complete = complete
                    rep.assembly_moves = moves
                    rep.assembly_certified = certified
                    rep.assembly_flagged = flagged
                    rep.blocking_witness = [
                        {"parts": m.get("parts", []), "flag": m.get("flag", "")}
                        for m in data.get("moves", [])
                        if not m.get("certified", True)
                    ][:6]
                if complete:
                    break

    rep.full_certified = rep.physical_ok and (rep.assembly_complete if run_assembly_plan else True)
    (out_dir / f"{model_name}_cert.json").write_text(json.dumps(rep.to_dict(), indent=2))
    return rep, ldr_path
