#!/usr/bin/env python3
"""BrickMotion Forge MCP Server (JSON-RPC 2.0 over stdio).

Exposes our persistent C++20 `bm forge serve` physics kernel, BrickSDK primitives,
MotifLibrary RAG search, and Metal `bmshot` 6-view studio renderer as standard MCP tools
so any frontier AI coding agent (Claude / Antigravity / Codex / Gemini) can interactively
design, verify, render, and refine complex multi-scale LEGO vehicles live!

Run:
    python/.venv/bin/python python/forge/mcp_server.py
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "python") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "python"))

from forge.brick_sdk import Assembly, ForgeClient, ForgeError  # noqa: E402

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "forge_reset",
        "description": "Reset the live BrickMotion Forge assembly workspace with a palette and strict physics/colour checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "palette": {"description": "Named palette (e.g. 'hot_rod', 'rosso') or LDraw colour slot dict."},
                "check_overlaps": {"type": "boolean", "default": True},
                "check_colours": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "forge_part_info",
        "description": "Query exact LDraw bounding box, all physical connectors, legal real-world LEGO colours, and mirror twin for a part.",
        "inputSchema": {
            "type": "object",
            "properties": {"part": {"type": "string"}},
            "required": ["part"],
        },
    },
    {
        "name": "forge_place",
        "description": "Place a single LEGO part (or root if assembly is empty) with real-time C++20 collision & colour checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "is_root": {"type": "boolean", "default": False},
                "part": {"type": "string"},
                "pos": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "rot": {"description": "'r0'..'r3' or 9-float row-major 3x3 matrix", "default": "r0"},
                "color": {"description": "LDraw int or palette slot ('primary','secondary','accent','trim','interior','structure','rim','chrome','headlens','taillens','amber','glass')"},
                "group": {"type": "string", "default": "body"},
                "name": {"type": "string", "default": ""},
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["part", "pos"],
        },
    },
    {
        "name": "forge_batch",
        "description": "Execute an atomic batch of place/mate/root operations with optional automatic mirror_x across X=0.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ops": {"type": "array", "items": {"type": "object"}},
                "mirror_x": {"type": "boolean", "default": False},
                "atomic": {"type": "boolean", "default": True},
                "group": {"type": "string", "default": "body"},
            },
            "required": ["ops"],
        },
    },
    {
        "name": "forge_free_ports",
        "description": "Query open/unoccupied LEGO connectors in the live assembly filtered by group, bounding box, normal direction, or male/female gender.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "group": {"type": "string"},
                "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 6, "maxItems": 6},
                "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "male": {"type": "boolean"},
                "limit": {"type": "integer", "default": 64},
            },
        },
    },
    {
        "name": "forge_checkpoint",
        "description": "Save an O(1) transactional checkpoint of the live assembly for safe experimentation / backtracking.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "forge_rollback",
        "description": "Roll the live assembly back to a previously saved checkpoint snap_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"snap_id": {"type": "integer"}},
            "required": ["snap_id"],
        },
    },
    {
        "name": "forge_verify",
        "description": "Run ALL C++20 physical gates (connected, overlaps, pivots, keepouts, craft, stability, optional build certification) and return zone-tagged faults.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keepouts": {"type": "boolean", "default": True},
                "certify": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "forge_render_sheet",
        "description": "Render a 6-View Metal Studio Inspection Sheet (Front 3/4, Rear 3/4, Side, Front, Rear, Roof-Off Interior Cutaway) PNG.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_png": {"type": "string"},
                "title": {"type": "string", "default": "BrickMotion Forge Inspection"},
                "hide_roof_groups": {"type": "array", "items": {"type": "string"}, "default": ["greenhouse_roof", "cabin_roof"]},
            },
            "required": ["out_png"],
        },
    },
    {
        "name": "forge_export",
        "description": "Export the live assembly as a multi-submodel Studio .mpd file and/or BrickLink Wanted List .xml.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "default": "forge_vehicle"},
                "out_mpd": {"type": "string"},
                "out_xml": {"type": "string"},
            },
        },
    },
    {
        "name": "forge_search_motifs",
        "description": "Search the mined AFOL MotifLibrary (from 284+ real MOCs) by text query, role, and scale class.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "role": {"type": "string", "default": ""},
                "scale": {"type": "string", "default": ""},
                "top_k": {"type": "integer", "default": 6},
            },
        },
    },
]


class ForgeMcpServer:
    def __init__(self) -> None:
        self.client = ForgeClient()
        self.client.start()
        self.asm = Assembly(self.client)

    def dispatch_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "forge_reset":
            self.asm.reset(
                palette=args.get("palette", "hot_rod"),
                check_overlaps=bool(args.get("check_overlaps", True)),
                check_colours=bool(args.get("check_colours", True)),
            )
            return {"ok": True}
        if name == "forge_part_info":
            return self.client.part_info(args["part"])
        if name == "forge_place":
            if args.get("is_root"):
                pid = self.asm.root(
                    args["part"], args["pos"], rot=args.get("rot", "r0"),
                    color=args.get("color", "structure"), name=args.get("name", "base"),
                    group=args.get("group", "structural_core"),
                )
                return {"ok": True, "id": pid}
            pid = self.asm.place(
                args["part"], args["pos"], rot=args.get("rot", "r0"),
                color=args.get("color", "primary"), name=args.get("name", ""),
                group=args.get("group"), dry_run=bool(args.get("dry_run", False)), strict=False,
            )
            return {"ok": pid is not None, "id": pid}
        if name == "forge_batch":
            return self.asm.batch(
                args["ops"],
                mirror_x=bool(args.get("mirror_x", False)),
                atomic=bool(args.get("atomic", True)),
                group=args.get("group"),
                strict=False,
            )
        if name == "forge_free_ports":
            ports = self.asm.free_ports(
                group=args.get("group", ""),
                bbox=args.get("bbox"),
                normal=args.get("normal"),
                male=args.get("male"),
                limit=int(args.get("limit", 64)),
            )
            return {"ok": True, "count": len(ports), "ports": ports}
        if name == "forge_checkpoint":
            return {"ok": True, "snap_id": self.asm.checkpoint()}
        if name == "forge_rollback":
            return {"ok": True, "pieces": self.asm.rollback(int(args["snap_id"]))}
        if name == "forge_verify":
            rep = self.asm.verify(
                keepouts=bool(args.get("keepouts", True)),
                certify=bool(args.get("certify", False)),
            )
            return {
                "ok": True, "pass": rep.passed, "summary": rep.summary(),
                "pieces": rep.pieces, "exposed_top_studs": rep.exposed_top_studs,
                "bbox_ldu": rep.bbox_ldu, "gates": rep.gates, "faults": rep.faults[:25],
            }
        if name == "forge_render_sheet":
            p = self.asm.render_sheet(
                args["out_png"],
                title=args.get("title", "BrickMotion Forge Inspection"),
                hide_roof_groups=args.get("hide_roof_groups", ["greenhouse_roof", "cabin_roof"]),
            )
            return {"ok": True, "png": str(p)}
        if name == "forge_export":
            return self.asm.export(
                name=args.get("name", "forge_vehicle"),
                out_mpd=args.get("out_mpd"),
                out_xml=args.get("out_xml"),
            )
        if name == "forge_search_motifs":
            from forge.motif_miner import MotifLibrary
            lib = MotifLibrary.load_default()
            hits = lib.search(
                query=args.get("query", ""),
                role=args.get("role", ""),
                scale=args.get("scale", ""),
                top_k=int(args.get("top_k", 6)),
            )
            return {"ok": True, "count": len(hits), "motifs": hits}
        raise ForgeError(f"unknown tool: {name}")

    def serve(self) -> None:
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            req_id = None
            try:
                msg = json.loads(raw)
                req_id = msg.get("id")
                method = msg.get("method", "")
                params = msg.get("params") or {}
                if method == "initialize":
                    result = {
                        "protocolVersion": "2024-11-05",
                        "serverInfo": {"name": "brickmotion-forge", "version": "1.0.0"},
                        "capabilities": {"tools": {}},
                    }
                elif method == "notifications/initialized":
                    continue
                elif method == "tools/list":
                    result = {"tools": TOOLS}
                elif method == "tools/call":
                    out = self.dispatch_tool(params["name"], params.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]}
                else:
                    result = {"ok": True}
                if req_id is not None:
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}) + "\n")
                    sys.stdout.flush()
            except Exception as e:
                if req_id is not None:
                    sys.stdout.write(json.dumps({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": str(e), "data": traceback.format_exc()},
                    }) + "\n")
                    sys.stdout.flush()
        self.client.close()


if __name__ == "__main__":
    ForgeMcpServer().serve()
