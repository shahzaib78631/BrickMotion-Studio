#!/usr/bin/env python3
"""BrickMotion Forge CLI — Unified entrypoint for Neuro-Symbolic Vehicle Building.

Commands:
  create       Create a complete verified LEGO vehicle from a text prompt (+ optional ref image / mesh)
  mesh2brick   Convert any 3D `.obj`/`.stl`/`.glb` mesh into a verified SNOT + curved-slope LEGO model
  mine-motifs  Mine the Studio `.io` MOC corpus into `native/data/forge/motif_library.json`
  build-dict   Build the 350-part AFOL Shape Dictionary `native/data/forge/part_dict.json`
  search       Search the mined AFOL MotifLibrary
  mcp          Start the JSON-RPC 2.0 MCP server for interactive frontier coding agents
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient  # noqa: E402
from forge.mcp_server import ForgeMcpServer  # noqa: E402
from forge.motif_miner import DEFAULT_CORPUS_DIR, DEFAULT_LIBRARY_PATH, MotifLibrary, mine_corpus  # noqa: E402
from forge.orchestrator import ForgeOrchestrator, make_provider  # noqa: E402
from forge.part_dict import DEFAULT_DICT_PATH, build_part_dictionary  # noqa: E402
from forge.surface_solver import MeshSurface, SurfaceSolveOptions, SurfaceSolver  # noqa: E402


def cmd_create(args: argparse.Namespace) -> int:
    provider = make_provider(args.provider)
    print(f"[forge] Provider: {provider.name} | Prompt: {args.prompt!r}")
    with ForgeClient() as client:
        orch = ForgeOrchestrator(client, provider=provider)
        res = orch.create(
            args.prompt,
            Path(args.out),
            mesh_path=Path(args.mesh) if args.mesh else None,
            ref_images=[Path(p) for p in args.ref] if args.ref else (),
            max_critique_rounds=args.rounds,
        )
    print(res.report.summary())
    print(f"  MPD:   {res.mpd_path}")
    print(f"  XML:   {res.xml_path}")
    print(f"  Sheet: {res.sheet_path}")
    print(f"  Time:  {res.elapsed_sec:.2f}s")
    return 0 if res.report.passed else 1


def cmd_mesh2brick(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    surf = MeshSurface.from_file(Path(args.mesh), width_studs=args.width).sample()
    palette = {
        "primary": args.primary, "secondary": args.secondary, "accent": args.accent,
        "trim": 0, "interior": 19, "structure": 72, "rim": 179, "chrome": 179,
        "glass": 40, "headlens": 47, "taillens": 36, "amber": 57,
    }
    with ForgeClient() as client:
        asm = Assembly(client, palette=palette, check_overlaps=True, check_colours=True)
        solver = SurfaceSolver()
        stats = solver.solve(asm, surf, SurfaceSolveOptions(add_rear_wing=args.wing))
        rep = asm.verify(keepouts=True)
        name = Path(args.mesh).stem
        mpd = out_dir / f"{name}.mpd"
        xml = out_dir / f"{name}.xml"
        sheet = out_dir / f"{name}_sheet.png"
        asm.export(out_mpd=mpd, out_xml=xml, name=name)
        asm.render_sheet(sheet, title=f"Mesh2Brick: {name} ({rep.pieces} pcs)")
    print("Stats:", stats)
    print(rep.summary())
    print(f"  MPD:   {mpd}")
    print(f"  Sheet: {sheet}")
    return 0 if rep.passed else 1


def cmd_search(args: argparse.Namespace) -> int:
    lib = MotifLibrary.load_default()
    hits = lib.search(args.query, role=args.role, scale=args.scale, top_k=args.top_k)
    print(json.dumps(hits, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="forge", description="BrickMotion Forge Vehicle Builder CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="Generate a verified LEGO vehicle from a prompt")
    p_create.add_argument("prompt", type=str)
    p_create.add_argument("--out", type=str, default="docs/diagnostics/car8/forge/out")
    p_create.add_argument("--provider", type=str, default="auto", choices=["auto", "gemini", "anthropic", "openai", "local"])
    p_create.add_argument("--mesh", type=str, default=None, help="Optional target 3D mesh (.obj/.stl/.glb)")
    p_create.add_argument("--ref", action="append", default=[], help="Optional reference photo path(s)")
    p_create.add_argument("--rounds", type=int, default=2)
    p_create.set_defaults(func=cmd_create)

    p_m2b = sub.add_parser("mesh2brick", help="Convert any .obj/.stl/.glb 3D mesh to SNOT LEGO")
    p_m2b.add_argument("mesh", type=str)
    p_m2b.add_argument("--width", type=int, default=16)
    p_m2b.add_argument("--out", type=str, default="docs/diagnostics/car8/forge/mesh2brick")
    p_m2b.add_argument("--primary", type=int, default=4)
    p_m2b.add_argument("--secondary", type=int, default=0)
    p_m2b.add_argument("--accent", type=int, default=15)
    p_m2b.add_argument("--wing", action="store_true")
    p_m2b.set_defaults(func=cmd_mesh2brick)

    p_mine = sub.add_parser("mine-motifs", help="Mine Studio .io MOCs into MotifLibrary")
    p_mine.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR)
    p_mine.add_argument("--out", type=Path, default=DEFAULT_LIBRARY_PATH)
    p_mine.add_argument("--max-motifs", type=int, default=1200)
    p_mine.set_defaults(func=lambda a: (mine_corpus(a.corpus, a.out, max_motifs=a.max_motifs), 0)[1])

    p_dict = sub.add_parser("build-dict", help="Build 350-part AFOL Shape Dictionary")
    p_dict.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS_DIR)
    p_dict.add_argument("--out", type=Path, default=DEFAULT_DICT_PATH)
    p_dict.add_argument("--top-n", type=int, default=350)
    p_dict.set_defaults(func=lambda a: (build_part_dictionary(a.corpus, out_path=a.out, top_n=a.top_n), 0)[1])

    p_s = sub.add_parser("search", help="Search the mined MotifLibrary")
    p_s.add_argument("query", nargs="?", default="")
    p_s.add_argument("--role", default="")
    p_s.add_argument("--scale", default="")
    p_s.add_argument("--top-k", type=int, default=6)
    p_s.set_defaults(func=cmd_search)

    p_mcp = sub.add_parser("mcp", help="Run JSON-RPC 2.0 MCP server on stdio")
    p_mcp.set_defaults(func=lambda _: (ForgeMcpServer().serve(), 0)[1])

    ns = ap.parse_args(argv)
    return int(ns.func(ns))


if __name__ == "__main__":
    raise SystemExit(main())
