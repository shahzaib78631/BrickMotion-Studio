"""Stage-4 Multimodal Vision-Language Art Director & Surgical Local Region Repair Loop.

Inspects the actual 6-view Apple Metal `bmshot` studio sheet alongside the user's prompt
and optional reference image, diagnoses specific visual craftsmanship defects tied to named
semantic regions, unlocks ONLY the affected region(s) while pinning all passing regions,
re-compiles + re-certifies, and strictly accepts repairs that improve visual quality while
preserving 0 overlaps, 1 connected component, and physical stability!
"""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
from typing import Any

from .certify import CertificationReport, certify_world
from .domains.vehicle8w import VehicleSpec, rebuild_vehicle_regions
from .human_study import HumanDesignKB, HumanDesignProfile
from .motifs import MotifAtlas
from .render import render_studio_sheet
from .skeleton import BrickWorld
from .vlm import VLMClient


VLM_ART_DIRECTOR_SYSTEM = """You are a brutally honest LEGO Master Builder and industrial design Art Director reviewing a 6-view studio render of a compiled 8-wide LEGO MOC against the user's prompt (and optional reference photo / human reference design).

Look carefully at ALL 6 views (Front 3/4, Rear 3/4, Side Profile, Front Elevation, Rear Elevation, Top Overview).
Do NOT be polite. Hunt specifically for:
1. Subject Recognizability: Does the silhouette, roofline, nose, grille, lights, side flank, and rear unmistakably look like what was asked for?
2. Blockiness / Proportions: Is the roof too tall/boxy, nose too flat, rear unfinished, or proportions wrong?
3. Surface Cleanliness & Human Craftsmanship: Are there ugly steps between wheel arches and doors, floating gaps, missing signature details (wing, sideblade, roof box, exhausts, headlights), or unrequested colors/stripes?

Return ONLY a JSON object with this exact schema:
{
  "overall_score_10": <float 1.0 to 10.0>,
  "recognizability_10": <float 1.0 to 10.0>,
  "cleanliness_10": <float 1.0 to 10.0>,
  "verdict": "accept" | "repair",
  "summary": "<1-2 crisp sentences describing what works and the single biggest visual flaw>",
  "defects": [
    {
      "region": "front_fascia" | "hood" | "doors_flank" | "greenhouse" | "rear_deck" | "rear_fascia" | "rear_wing" | "roof_accessory" | "palette",
      "issue": "<concrete visual problem seen in the render>",
      "spec_patch": { "<valid VehicleSpec field>": "<new value>" }
    }
  ]
}
Keep `spec_patch` strictly to valid VehicleSpec fields (windscreen, roof_style, roof_color_role, roof_accessory, hood_profile, hood_detail, grille_style, grille_recess, headlight_style, splitter_style, flank_style, taillight_style, exhaust_style, wing_style, palette). If the build already looks clean and faithful (>=8.2), set verdict="accept" and defects=[]."""


VLM_GENERAL_CRITIC_SYSTEM = """You are a LEGO Master Builder Art Director reviewing a 6-view studio render of a non-vehicle LEGO MOC (starfighter, architecture, or 3D mesh sculpture).
Inspect all 6 views for recognizability, structural polish, color fidelity, SNOT detailing, and silhouette cleanliness.
Return ONLY JSON:
{
  "overall_score_10": <float 1.0..10.0>,
  "recognizability_10": <float 1.0..10.0>,
  "cleanliness_10": <float 1.0..10.0>,
  "verdict": "accept" | "needs_polish",
  "summary": "<1-2 crisp sentences>",
  "suggested_refinements": ["<concrete LEGO part/SNOT improvement>", ...]
}"""


def run_general_visual_critic(
    sheet_path: Path,
    prompt: str,
    domain: str,
    cert: CertificationReport,
    out_dir: Path,
    *,
    vlm: VLMClient | None = None,
    reference_image: Path | None = None,
    human_brief: str = "",
) -> dict[str, Any] | None:
    """Run multimodal VLM visual critique on any non-vehicle domain sheet and save `critic_review.json`."""
    if vlm is None or not vlm.is_live:
        return None
    images = [sheet_path]
    if reference_image is not None and reference_image.exists():
        images.append(reference_image)
    user_msg = (
        f"Domain: {domain}\nUser prompt: {prompt}\n"
        f"Physical certification: {json.dumps(cert.to_dict())}\n"
        f"{human_brief}\nInspect all 6 studio views critically."
    )
    try:
        review = vlm.complete_json(VLM_GENERAL_CRITIC_SYSTEM, user_msg, images=images)
        (out_dir / "critic_review.json").write_text(json.dumps(review, indent=2))
        return review
    except Exception as exc:
        return {"error": str(exc)}


def run_visual_critic_loop(
    world: BrickWorld,
    spec: VehicleSpec,
    frame: dict[str, Any],
    prompt: str,
    out_dir: Path,
    *,
    vlm: VLMClient | None = None,
    motifs: MotifAtlas | None = None,
    human_kb: HumanDesignKB | None = None,
    study_profile: HumanDesignProfile | None = None,
    reference_image: Path | None = None,
    max_rounds: int = 2,
    run_assembly_plan: bool = True,
) -> tuple[VehicleSpec, CertificationReport, Path, Path, list[dict[str, Any]]]:
    """Run render -> VLM Art Director critique -> surgical local region repair -> verify."""
    out_dir.mkdir(parents=True, exist_ok=True)
    history: list[dict[str, Any]] = []

    cert, ldr_path = certify_world(world, out_dir, model_name="round0", run_assembly_plan=run_assembly_plan)
    sheet_path = render_studio_sheet(
        ldr_path,
        out_dir / "round0_sheet.png",
        header=f"BrickArchitect | {spec.title} (Round 0)",
        footer=(
            f"Pieces: {cert.pieces} | Overlaps: {cert.overlaps} | Groups: {cert.groups} | "
            f"Stands: {cert.stands} | SNOT: {cert.snot_ratio*100:.0f}% | Smooth: {cert.smooth_ratio*100:.0f}% | "
            f"Assembly: {cert.assembly_certified}/{cert.assembly_moves}"
        ),
        reference_image=reference_image,
    )
    best_state = world.clone_state()
    best_spec = VehicleSpec(**asdict(spec)).normalized()
    best_cert = cert
    best_ldr = ldr_path
    best_sheet = sheet_path
    best_score = 0.0

    if vlm is None or not vlm.is_live or max_rounds <= 0:
        return best_spec, best_cert, best_ldr, best_sheet, history

    human_brief = ""
    if human_kb is not None or study_profile is not None:
        kb_use = human_kb if human_kb is not None else HumanDesignKB()
        precs = kb_use.retrieve_precedents(prompt, archetype=best_spec.archetype, limit=3) if kb_use.profiles else []
        brief_txt = kb_use.format_vlm_design_brief(prompt, precs, domain="vehicle8w", extra_study=study_profile)
        if brief_txt:
            human_brief = f"\n{brief_txt}\n"

    for rnd in range(1, max_rounds + 1):
        images = [best_sheet]
        if reference_image is not None and reference_image.exists():
            images.append(reference_image)
        user_msg = (
            f"User prompt: {prompt}\n"
            f"Current VehicleSpec: {json.dumps(asdict(best_spec), indent=2)}\n"
            f"Native physical certification: {json.dumps(best_cert.to_dict())}\n"
            f"{human_brief}"
            f"Inspect the 6-view studio sheet carefully and identify any local region defects to repair."
        )
        try:
            critique = vlm.complete_json(VLM_ART_DIRECTOR_SYSTEM, user_msg, images=images)
        except Exception as exc:
            history.append({"round": rnd, "error": str(exc)})
            break

        score = float(critique.get("overall_score_10", 0.0))
        if rnd == 1:
            best_score = score
        history.append({"round": rnd, "critique": critique})

        defects = critique.get("defects") or []
        if critique.get("verdict") == "accept" or not defects:
            break

        # Apply surgical patches ONLY to the named defective regions (deduplicated cleanly)!
        cand_spec = VehicleSpec(**asdict(best_spec))
        unlock_regions: list[str] = []
        valid_fields = set(asdict(cand_spec).keys())
        for d in defects:
            reg = str(d.get("region", ""))
            if reg == "palette":
                for body_reg in ("hood", "front_fascia", "doors_flank", "rear_fascia"):
                    if body_reg not in unlock_regions:
                        unlock_regions.append(body_reg)
            elif reg and reg not in unlock_regions:
                unlock_regions.append(reg)
            patch = d.get("spec_patch") or {}
            if isinstance(patch, dict):
                for k, v in patch.items():
                    if k == "palette" and isinstance(v, dict):
                        cand_spec.palette.update(v)
                    elif k in valid_fields and k not in ("wheelbase_studs", "front_overhang_studs", "rear_overhang_studs"):
                        setattr(cand_spec, k, v)
        cand_spec.normalized()
        if not unlock_regions:
            break

        rebuild_vehicle_regions(world, cand_spec, frame, unlock_regions, motifs=motifs)
        cand_cert, cand_ldr = certify_world(
            world, out_dir, model_name=f"round{rnd}", run_assembly_plan=run_assembly_plan
        )
        cand_sheet = render_studio_sheet(
            cand_ldr,
            out_dir / f"round{rnd}_sheet.png",
            header=f"BrickArchitect | {cand_spec.title} (Round {rnd} Repaired: {','.join(unlock_regions)})",
            footer=(
                f"Pieces: {cand_cert.pieces} | Overlaps: {cand_cert.overlaps} | Groups: {cand_cert.groups} | "
                f"Stands: {cand_cert.stands} | SNOT: {cand_cert.snot_ratio*100:.0f}% | Smooth: {cand_cert.smooth_ratio*100:.0f}% | "
                f"Assembly: {cand_cert.assembly_certified}/{cand_cert.assembly_moves}"
            ),
            reference_image=reference_image,
        )

        # Keep candidate strictly if physically certified, assembly-certified (no regression!), AND retains its windscreen!
        ws_parts = {"65632", "65633", "92583", "4176", "62360"}
        had_ws = any(b.part in ws_parts for b in best_state)
        has_ws = any(b.part in ws_parts for b in world.bricks)
        cert_ok = cand_cert.physical_ok and (cand_cert.full_certified or not best_cert.full_certified)
        ws_ok = (not had_ws) or has_ws
        if cert_ok and ws_ok:
            best_state = world.clone_state()
            best_spec = cand_spec
            best_cert = cand_cert
            best_ldr = cand_ldr
            best_sheet = cand_sheet
            history[-1]["accepted_repair"] = True
            history[-1]["repaired_regions"] = unlock_regions
        else:
            world.restore_state(best_state)
            history[-1]["accepted_repair"] = False
            reason = "windscreen lost after repair" if not ws_ok else "certification regressed after repair"
            history[-1]["reject_reason"] = reason

    (out_dir / "critic_history.json").write_text(json.dumps(history, indent=2))
    return best_spec, best_cert, best_ldr, best_sheet, history
