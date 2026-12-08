"""CLI Entrypoint for BrickArchitect: `python -m moc_architect <build|study|mine-motifs|benchmark>`."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import time

from .catalog import PartCatalog
from .certify import certify_world
from .critic import run_general_visual_critic, run_visual_critic_loop
from .domains.general import (
    compile_architecture,
    compile_mesh_moc,
    compile_starfighter,
    detect_domain,
)
from .domains.vehicle8w import (
    compile_vehicle,
    plan_vehicle_spec,
    synthesize_vehicle_target,
)
from .human_study import (
    DEFAULT_KB_PATH,
    HumanDesignKB,
    HumanDesignProfile,
    build_human_design_kb,
    study_human_moc,
)
from .motifs import DEFAULT_ATLAS_PATH, MotifAtlas, mine_motif_atlas
from .render import render_gallery_grid, render_single_view, render_studio_sheet
from .skeleton import BrickWorld
from .vlm import VLMClient


def build_moc(
    prompt: str,
    out_dir: Path,
    *,
    domain: str = "auto",
    image_path: Path | None = None,
    mesh_path: Path | None = None,
    study_path: Path | None = None,
    exclude_sources: tuple[str, ...] = (),
    backend: str = "auto",
    critic_rounds: int = 1,
    run_assembly_plan: bool = True,
) -> dict:
    t0 = time.monotonic()
    out_dir.mkdir(parents=True, exist_ok=True)
    dom = detect_domain(prompt, mesh_path) if domain == "auto" else domain
    vlm = VLMClient(backend=backend)
    cat = PartCatalog()
    human_kb = HumanDesignKB(DEFAULT_KB_PATH)

    study_profile: HumanDesignProfile | None = None
    extra_motifs = []
    if study_path is not None and study_path.exists():
        study_profile, extra_motifs = study_human_moc(study_path)
        (out_dir / "studied_human_moc.json").write_text(json.dumps(study_profile.to_dict(), indent=2))

    motifs = MotifAtlas(DEFAULT_ATLAS_PATH, extra_motifs=extra_motifs)
    world = BrickWorld(cat)
    try:
        if dom == "vehicle8w":
            spec = plan_vehicle_spec(
                prompt,
                image_path=image_path,
                vlm=vlm,
                human_kb=human_kb,
                study_profile=study_profile,
                exclude_sources=exclude_sources,
            )
            precedents = human_kb.retrieve_precedents(
                prompt, archetype=spec.archetype, exclude_terms=exclude_sources, limit=4
            )
            prefer_sources = {p.source_name for p in precedents}
            if study_profile is not None:
                prefer_sources.add(study_profile.source_name)

            target = synthesize_vehicle_target(spec, prompt=prompt, image_path=image_path)
            target.render_target_preview(out_dir / "target_3d_views.png")
            frame = compile_vehicle(
                world,
                spec,
                motifs=motifs,
                prefer_sources=prefer_sources,
                exclude_sources=exclude_sources,
            )
            spec, cert, ldr_path, sheet_path, history = run_visual_critic_loop(
                world,
                spec,
                frame,
                prompt,
                out_dir,
                vlm=vlm,
                motifs=motifs,
                human_kb=human_kb,
                study_profile=study_profile,
                reference_image=image_path,
                max_rounds=critic_rounds,
                run_assembly_plan=run_assembly_plan,
            )
            final_ldr = out_dir / "final.ldr"
            final_ldr.write_text(ldr_path.read_text(encoding="utf-8"), encoding="utf-8")
            (out_dir / "spec.json").write_text(json.dumps(asdict(spec), indent=2))
            hero_png = render_single_view(final_ldr, out_dir / "hero_34.png", azimuth=35.0, elevation=22.0, width=640, height=440)
            result = {
                "domain": dom,
                "prompt": prompt,
                "backend": vlm.backend,
                "ldr": str(final_ldr),
                "sheet": str(sheet_path),
                "hero_png": str(hero_png),
                "target_preview": str(out_dir / "target_3d_views.png"),
                "human_precedents": [p.title for p in precedents[:3]],
                "studied_human_moc": study_profile.title if study_profile else None,
                "grafted_motifs": list(world.grafted_motifs),
                "certification": cert.to_dict(),
                "critic_rounds": len(history),
                "elapsed_sec": round(time.monotonic() - t0, 2),
            }
        elif dom in ("starfighter", "architecture", "mesh"):
            mesh_stats = None
            if dom == "starfighter":
                target = compile_starfighter(world, prompt, image_path=image_path)
                header_prefix = "BrickArchitect"
            elif dom == "architecture":
                target = compile_architecture(world, prompt, image_path=image_path)
                header_prefix = "BrickArchitect"
            elif mesh_path is not None:
                target, mesh_stats = compile_mesh_moc(world, mesh_path, prompt=prompt)
                header_prefix = "BrickArchitect Mesh"
            else:
                raise ValueError("Pass --mesh for mesh domain")

            cert, final_ldr = certify_world(world, out_dir, model_name="final", run_assembly_plan=run_assembly_plan)
            sheet_path = render_studio_sheet(
                final_ldr,
                out_dir / "final_sheet.png",
                header=f"{header_prefix} | {target.title}",
                footer=(
                    f"Pieces: {cert.pieces} | Overlaps: {cert.overlaps} | Groups: {cert.groups} | "
                    f"Stands: {cert.stands} | SNOT: {cert.snot_ratio*100:.0f}% | Smooth: {cert.smooth_ratio*100:.0f}% | "
                    f"Assembly: {cert.assembly_certified}/{cert.assembly_moves}"
                ),
                reference_image=image_path,
            )
            review = None
            if critic_rounds > 0 and vlm.is_live:
                brief = human_kb.format_vlm_design_brief(prompt, [], domain=dom, extra_study=study_profile)
                review = run_general_visual_critic(
                    sheet_path, prompt, dom, cert, out_dir,
                    vlm=vlm, reference_image=image_path, human_brief=brief,
                )
            hero_png = render_single_view(final_ldr, out_dir / "hero_34.png", azimuth=35.0, elevation=24.0, width=640, height=440)
            result = {
                "domain": dom,
                "prompt": prompt,
                "backend": vlm.backend,
                "ldr": str(final_ldr),
                "sheet": str(sheet_path),
                "hero_png": str(hero_png),
                "certification": cert.to_dict(),
                "critic_review": review,
                "elapsed_sec": round(time.monotonic() - t0, 2),
            }
            if mesh_stats is not None:
                result["mesh_stats"] = mesh_stats
        else:
            raise ValueError(f"Unsupported domain {dom!r}")
        (out_dir / "result.json").write_text(json.dumps(result, indent=2))
        return result
    finally:
        cat.close()


SHOWCASE_PROMPTS: tuple[tuple[str, str, str], ...] = (
    ("01_countach_white", "vehicle8w", "1985 Lamborghini Countach LP5000 QV in white with rear wing and red interior"),
    ("02_audi_r8_white", "vehicle8w", "Audi R8 V10 supercar in white with contrasting black sideblades and hexagonal grille"),
    ("03_porsche_911_gt3", "vehicle8w", "Porsche 911 GT3 RS in white with red accents, round headlights and tall track rear wing"),
    ("04_audi_rs6_avant", "vehicle8w", "Audi RS6 Avant DTM wagon in dark gray with geometric red and silver camo livery and black roof cargo box"),
    ("05_bmw_m3_e30", "vehicle8w", "Classic red BMW M3 E30 touring coupe with twin kidney grille and classic black side trim"),
    ("06_mustang_gt350", "vehicle8w", "Dark blue Ford Mustang Shelby GT350 muscle fastback with white center racing stripes"),
    ("07_starfighter", "starfighter", "Sleek white and red delta-wing rebel starfighter with trans-blue canopy and twin afterburners"),
    ("08_cottage", "architecture", "Cozy tan stone cottage with dark red pitched gable roof, recessed trans-blue windows and wooden door"),
)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m moc_architect", description="BrickArchitect AI LEGO MOC System")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="Generate, certify, render, and visually polish a LEGO MOC")
    p_build.add_argument("prompt", help="Text description of the MOC to design")
    p_build.add_argument("--out", type=Path, required=True, help="Output directory")
    p_build.add_argument("--domain", default="auto", choices=("auto", "vehicle8w", "starfighter", "architecture", "mesh"))
    p_build.add_argument("--image", type=Path, default=None, help="Optional reference photo")
    p_build.add_argument("--mesh", type=Path, default=None, help="Optional 3D mesh (.obj/.glb/.stl)")
    p_build.add_argument("--study", type=Path, default=None, help="Optional human MOC (.io/.ldr/.mpd) to study & emulate")
    p_build.add_argument("--exclude-source", action="append", default=[], help="Exclude human corpus titles containing this term")
    p_build.add_argument("--backend", default="auto", choices=("auto", "claude-cli", "anthropic", "openai", "gemini", "offline"))
    p_build.add_argument("--critic-rounds", type=int, default=1)
    p_build.add_argument("--no-plan", action="store_true", help="Skip bm plan assembly replay for faster iteration")

    p_study = sub.add_parser("study", help="Analyze ANY human LEGO MOC (.io/.ldr/.mpd) to inspect its techniques & motifs")
    p_study.add_argument("path", type=Path, help="Path to human .io, .ldr, or .mpd MOC file")
    p_study.add_argument("--out", type=Path, default=None, help="Optional path to save JSON analysis report")

    p_mine = sub.add_parser("mine-motifs", help="Build full HumanDesignKB & anchor-exact MotifAtlas from human MOC corpus")
    p_mine.add_argument("--max-models", type=int, default=400)
    p_mine.add_argument("--exclude-title", action="append", default=[])
    p_mine.add_argument("--out", type=Path, default=DEFAULT_ATLAS_PATH)
    p_mine.add_argument("--kb-out", type=Path, default=DEFAULT_KB_PATH)

    p_bench = sub.add_parser("benchmark", help="Run multi-subject gallery benchmark (6 distinct cars + starfighter + cottage)")
    p_bench.add_argument("--out", type=Path, default=Path("output/brick_architect_gallery"))
    p_bench.add_argument("--backend", default="offline", choices=("auto", "claude-cli", "anthropic", "openai", "gemini", "offline"))
    p_bench.add_argument("--critic-rounds", type=int, default=0)
    p_bench.add_argument("--no-plan", action="store_true")

    args = parser.parse_args()
    if args.cmd == "study":
        profile, extracted = study_human_moc(args.path)
        report = {
            "profile": profile.to_dict(),
            "extracted_motifs": len(extracted),
            "sample_motifs": [
                {"motif_id": m.motif_id, "role": m.role, "anchor": m.anchor_part, "pieces": len(m.pieces), "idioms": m.idioms}
                for m in extracted[:12]
            ],
        }
        txt = json.dumps(report, indent=2)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(txt)
        print(txt)
        return

    if args.cmd == "mine-motifs":
        kb_s = build_human_design_kb(output_path=args.kb_out, max_models=args.max_models, exclude_terms=tuple(args.exclude_title))
        at_s = mine_motif_atlas(output_path=args.out, max_models=args.max_models, exclude_terms=tuple(args.exclude_title))
        print(json.dumps({"human_design_kb": kb_s, "motif_atlas": at_s}, indent=2))
        return

    if args.cmd == "build":
        res = build_moc(
            args.prompt,
            args.out,
            domain=args.domain,
            image_path=args.image,
            mesh_path=args.mesh,
            study_path=args.study,
            exclude_sources=tuple(args.exclude_source),
            backend=args.backend,
            critic_rounds=args.critic_rounds,
            run_assembly_plan=not args.no_plan,
        )
        print(json.dumps(res, indent=2))
        return

    if args.cmd == "benchmark":
        results = []
        gallery_entries = []
        for slug, dom, prompt in SHOWCASE_PROMPTS:
            res = build_moc(
                prompt,
                args.out / slug,
                domain=dom,
                backend=args.backend,
                critic_rounds=args.critic_rounds,
                run_assembly_plan=not args.no_plan,
            )
            results.append(res)
            c = res["certification"]
            status = "CERT" if c["full_certified"] else ("PHYS_OK" if c["physical_ok"] else "CHECK")
            graft_tag = f" | Graft {c['human_motifs_grafted']}" if c.get("human_motifs_grafted") else ""
            sub_txt = (
                f"{status} | {c['pieces']}pcs | ov={c['overlaps']} grp={c['groups']} | "
                f"SNOT {c['snot_ratio']*100:.0f}% Smooth {c['smooth_ratio']*100:.0f}%{graft_tag} | "
                f"Plan {c['assembly_certified']}/{c['assembly_moves']}"
            )
            gallery_entries.append((slug, sub_txt, Path(res["hero_png"])))
            print(f"[{slug}] {sub_txt} ({res['elapsed_sec']}s)", flush=True)
        gal = render_gallery_grid(gallery_entries, args.out / "gallery.png", cols=4)
        summary = {"gallery": str(gal), "results": results}
        (args.out / "benchmark_summary.json").write_text(json.dumps(summary, indent=2))
        print(f"\nGallery saved to: {gal}")


if __name__ == "__main__":
    main()
