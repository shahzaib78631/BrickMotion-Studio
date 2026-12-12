"""CountachBuilder: orchestrate the sub-assemblies, certify, render, export.

Pipeline: design sheet -> chassis -> interior -> engine -> body ->
native certification (overlaps=0, groups=1, stands=True) -> LDraw + 4-view
Metal render sheet with the blueprint reference -> assembly plan (optional).
"""
from __future__ import annotations

import json
from pathlib import Path

from .design import CarDesign, design_from_dict
from .kit import CarKit
from .chassis import build_chassis
from .interior import build_interior
from .engine import build_engine
from .body import build_body
from ..bricklayer import BrickBuild, ValidationReport

SHOWCASE_DIR = Path("/Users/mac/Projects/BrickMotion-Data/brickgen/car_race/deepseek")
BLUEPRINT_DIR = Path("/Users/mac/Projects/BrickMotion-Data/brickgen/car_blueprints")


def build_car(
    design: CarDesign,
    kit: CarKit | None = None,
    out_dir: Path = SHOWCASE_DIR,
    ref_image: Path | None = None,
    render: bool = True,
) -> dict:
    kit = kit or CarKit()
    slug = design.name.lower().replace(" ", "_").replace("(", "").replace(")", "").replace("-", "_")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    title = f"{design.name} ({design.year})"
    prompt = design.description
    with BrickBuild(title, prompt=prompt) as b:
        b.native  # ensure native engine is up
        kit.verify(b.native)

        build_chassis(b, design, kit)
        build_interior(b, design, kit)
        build_engine(b, design, kit)
        build_body(b, design, kit)

        rep: ValidationReport = b.validate()
        ldr = b.save_ldr(out_dir / f"{slug}.ldr")
        design_json = out_dir / f"{slug}.design.json"
        design_json.write_text(json.dumps(design.to_dict(), indent=2))

        png_path = None
        if render:
            png_path = b.render_sheet(out_dir / f"{slug}.png", size=384, ref_image=ref_image)

    result = {
        "name": slug,
        "title": title,
        "certified": rep.check.certified,
        "pieces": rep.check.pieces,
        "overlaps": rep.check.overlaps,
        "groups": rep.check.groups,
        "largest_group": rep.check.largest_group,
        "stands": rep.check.stands,
        "unsupported": rep.check.unsupported,
        "tipping": rep.check.tipping,
        "margin": round(rep.check.margin, 1),
        "mass": round(rep.check.mass, 1),
        "span_studs": rep.span_studs,
        "symmetry": rep.symmetry_score,
        "issues": rep.issues,
        "ldr": str(ldr),
        "png": str(png_path) if png_path else None,
        "design": str(design_json),
    }
    return result


def find_blueprint_ref(slug: str) -> Path | None:
    d = BLUEPRINT_DIR / slug
    if not d.is_dir():
        return None
    for name in ("countach_5000qv.png",):
        p = d / name
        if p.exists():
            return p
    return None


def main() -> None:
    import argparse

    from .design import COUNTACH_LP400

    ap = argparse.ArgumentParser(description="CarBuilder: deterministic certified LEGO car MOC.")
    ap.add_argument("--car", choices=["countach_lp400"], default="countach_lp400")
    ap.add_argument("--out", type=Path, default=SHOWCASE_DIR)
    ap.add_argument("--wing", action="store_true", help="add the LP500S-style rear wing")
    ap.add_argument("--no-render", action="store_true")
    a = ap.parse_args()

    design_dict = dict(COUNTACH_LP400)
    if a.wing:
        design_dict["wing"] = True
    design = design_from_dict(design_dict)

    print(design.summary(), flush=True)
    ref = find_blueprint_ref("countach_lp400")
    result = build_car(design, out_dir=a.out, ref_image=ref, render=not a.no_render)

    status = "CERTIFIED" if result["certified"] else "NEEDS_FIX"
    print(
        f"\n[{status}] {result['title']}: pieces={result['pieces']} overlaps={result['overlaps']} "
        f"groups={result['groups']}/{result['largest_group']} stands={result['stands']} "
        f"margin={result['margin']} sym={result['symmetry']*100:.0f}%",
        flush=True,
    )
    if result["issues"]:
        print("issues: " + "; ".join(result["issues"]), flush=True)
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
