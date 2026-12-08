"""End-to-end tests for BrickArchitect (`python/moc_architect`)."""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from moc_architect.catalog import (
    PartCatalog,
    ROT_Y90,
    SNOT_FACE_ROTATIONS,
    nearest_ldraw_color,
    resolve_color,
)
from moc_architect.certify import compute_craft_stats
from moc_architect.domains.general import compile_architecture, compile_mesh_moc, compile_starfighter
from moc_architect.domains.vehicle8w import (
    VehicleSpec,
    compile_vehicle,
    plan_vehicle_spec,
    rebuild_vehicle_regions,
    synthesize_vehicle_target,
)
from moc_architect.human_primitives import (
    build_flush_c_pillars,
    build_hinged_fastback_glass,
    build_studless_door_sill,
    place_human_canopy,
)
from moc_architect.human_study import DEFAULT_KB_PATH, HumanDesignKB, study_human_moc
from moc_architect.motifs import DEFAULT_ATLAS_PATH, MotifAtlas
from moc_architect.skeleton import BrickWorld
from moc_architect.surface_solver import mount_on_snot_face, place_snot_bracket_rail
from moc_architect.target import box_triangles
from moc_architect.vlm import extract_json


@pytest.fixture(scope="module")
def catalog() -> PartCatalog:
    cat = PartCatalog()
    yield cat
    cat.close()


def test_snot_face_rotations_exact_outward_normals():
    expected = {
        "up": np.array([0.0, -1.0, 0.0]),
        "down": np.array([0.0, 1.0, 0.0]),
        "front": np.array([0.0, 0.0, -1.0]),
        "rear": np.array([0.0, 0.0, 1.0]),
        "right": np.array([1.0, 0.0, 0.0]),
        "left": np.array([-1.0, 0.0, 0.0]),
    }
    for face, target_n in expected.items():
        for rot in SNOT_FACE_ROTATIONS[face]:
            assert abs(np.linalg.det(rot) - 1.0) < 1e-6, f"Non-proper rotation in {face}"
            out_n = rot @ np.array([0.0, -1.0, 0.0])
            assert np.allclose(out_n, target_n, atol=1e-6), f"{face} normal mismatch: {out_n} != {target_n}"


def test_snot_bracket_plate_tile_exact_mate(catalog: PartCatalog):
    w = BrickWorld(catalog)
    w.try_place("3020", 72, catalog.place_bottom_at("3020", -40.0, -24.0, 0.0, ROT_Y90), "base")
    place_snot_bracket_rail(w, "left", [(-50.0, -32.0, 0.0)], 0, "snot", bracket_part="99207")
    p_res = mount_on_snot_face(w, "left", "3023", 72, -64.0, 0.0, -42.0, "backing", rot_step=1, require_connected=True)
    t_res = mount_on_snot_face(w, "left", "3069b", 15, -72.0, 0.0, -42.0, "skin", rot_step=1, require_connected=True)
    assert p_res is not None and t_res is not None
    chk = w.check()
    assert chk.overlaps == 0
    assert chk.groups == 1
    assert chk.stands


def test_color_and_json_utilities():
    assert resolve_color("british_racing_green") == 288
    assert resolve_color("white") == 15
    assert nearest_ldraw_color((245, 245, 245)) == 15
    assert nearest_ldraw_color((200, 35, 25)) == 4
    parsed = extract_json('Here is the spec:\n```json\n{"verdict": "accept", "score": 9.1}\n```')
    assert parsed["verdict"] == "accept"


def test_distinct_vehicle_archetypes_certified(catalog: PartCatalog):
    prompts = [
        "1985 Lamborghini Countach LP5000 QV in white with rear wing",
        "Audi R8 V10 supercar in white with contrasting black sideblades",
        "Porsche 911 GT3 RS in white with tall track rear wing",
        "Audi RS6 Avant DTM wagon in dark gray with camo livery and roof cargo box",
        "Classic red BMW M3 E30 touring coupe with twin kidney grille",
    ]
    specs = [plan_vehicle_spec(p) for p in prompts]
    # Verify genuine architectural diversity across all 5 subjects (not clones!)
    assert len({s.roof_style for s in specs}) >= 4
    assert len({s.windscreen for s in specs}) >= 3
    assert len({s.flank_style for s in specs}) >= 4
    assert len({s.grille_style for s in specs}) >= 4

    w = BrickWorld(catalog)
    for spec, prompt in zip(specs, prompts):
        target = synthesize_vehicle_target(spec, prompt=prompt)
        assert len(target.views) == 5
        frame = compile_vehicle(w, spec)
        chk = w.check()
        assert chk.pieces >= 150, f"{spec.title} too sparse: {chk.pieces}"
        assert chk.overlaps == 0, f"{spec.title} has overlaps: {chk.overlaps}"
        assert chk.groups == 1, f"{spec.title} disconnected: groups={chk.groups}"
        assert chk.stands, f"{spec.title} unstable: {chk}"
        # Test surgical local region repair in ARBITRARY VLM defect order pins chassis & preserves windscreen!
        chassis_before = len(w.region_indices("chassis_wheels"))
        spec.wing_style = "ducktail"
        spec.hood_detail = "none"
        rebuild_vehicle_regions(w, spec, frame, ["rear_wing", "hood", "greenhouse", "front_fascia"])
        assert len(w.region_indices("chassis_wheels")) == chassis_before
        assert any(b.part in {"65632", "65633", "92583", "4176", "62360"} for b in w.bricks), f"{spec.title} lost windscreen!"
        assert w.check().overlaps == 0
        assert w.check().groups == 1


def test_general_domains_and_mesh_compilation(catalog: PartCatalog, tmp_path: Path):
    w = BrickWorld(catalog)
    compile_starfighter(w, "Sleek white and red delta starfighter with trans-blue canopy")
    chk_sf = w.check()
    snot_sf, smooth_sf, _ = compute_craft_stats(w)
    assert chk_sf.pieces >= 85 and chk_sf.overlaps == 0 and chk_sf.groups == 1 and chk_sf.stands
    assert snot_sf >= 0.08, f"Starfighter should have true SNOT detailing: {snot_sf:.3f}"

    compile_architecture(w, "Cozy tan stone cottage with dark red gable roof and trans-blue windows")
    chk_arch = w.check()
    snot_arch, smooth_arch, _ = compute_craft_stats(w)
    assert chk_arch.pieces >= 200 and chk_arch.overlaps == 0 and chk_arch.groups == 1 and chk_arch.stands
    assert snot_arch >= 0.04, f"Cottage should have true SNOT architectural planters/trim: {snot_arch:.3f}"

    # Write a synthetic stepped pyramid .obj mesh and compile through the domain-general mesh compiler
    obj_path = tmp_path / "pyramid.obj"
    tris = np.concatenate([
        box_triangles((-60.0, 0.0, -60.0), (60.0, 32.0, 60.0)),
        box_triangles((-40.0, 32.0, -40.0), (40.0, 56.0, 40.0)),
    ], axis=0)
    lines = []
    vi = 1
    for t in tris:
        for v in t:
            lines.append(f"v {v[0]} {v[1]} {v[2]}")
        lines.append(f"f {vi} {vi+1} {vi+2}")
        vi += 3
    obj_path.write_text("\n".join(lines) + "\n")
    _, stats = compile_mesh_moc(w, obj_path, target_width_studs=6)
    chk_m = w.check()
    assert stats["core"] + stats["top_skin"] > 0
    assert stats["snot"] > 0, "General 3D mesh compiler should apply 6-sided SNOT sidewall cladding"
    assert chk_m.overlaps == 0 and chk_m.groups == 1


def test_human_motif_atlas_and_design_kb(catalog: PartCatalog):
    if not DEFAULT_ATLAS_PATH.exists() or not DEFAULT_KB_PATH.exists():
        pytest.skip("Motif atlas or HumanDesignKB not built yet")
    atlas = MotifAtlas(DEFAULT_ATLAS_PATH)
    assert len(atlas.motifs) >= 150
    assert all(m.anchor_relative for m in atlas.motifs[:20])
    assert len(atlas.query("grille", limit=5)) >= 1
    assert len(atlas.query("side_flank", limit=5)) >= 1

    kb = HumanDesignKB(DEFAULT_KB_PATH)
    assert len(kb.profiles) >= 100
    precs = kb.retrieve_precedents("1985 Lamborghini Countach LP5000 QV in white", archetype="wedge_80s", limit=3)
    assert len(precs) >= 2
    brief = kb.format_vlm_design_brief("1985 Lamborghini Countach", precs)
    assert "PRECEDENTS" in brief and "PRINCIPLES" in brief

    # Verify live anchor-exact human motif grafting commits cleanly with 0 overlaps & 1 group!
    w = BrickWorld(catalog)
    spec = plan_vehicle_spec("1985 Lamborghini Countach LP5000 QV in white with rear wing")
    compile_vehicle(w, spec, motifs=atlas, prefer_sources={p.source_name for p in precs})
    chk = w.check()
    assert chk.overlaps == 0 and chk.groups == 1 and chk.stands
    assert len(w.grafted_motifs) >= 1, "Expected at least one real human SNOT subassembly grafted into vehicle!"

    # Verify studying a single real human MOC file works end-to-end
    sample_io = Path("../BrickMotion-Data/MOC/cars8")
    if sample_io.exists():
        io_files = sorted(p for p in sample_io.iterdir() if p.suffix.lower() == ".io")
        if io_files:
            prof, extracted = study_human_moc(io_files[0])
            assert prof.pieces >= 50 and len(prof.zone_techniques) >= 3
            assert isinstance(extracted, list)


def test_human_primitives_and_flush_greenhouses(catalog: PartCatalog):
    """Verify real-human Speed Champions primitives eliminate floating roof lids, brick staircases & exposed door studs."""
    # 1. Standalone 14-deg hinged fastback glass (`3937`+`3938`+`60581`+coplanar `15207`) -> 0 overlaps, 1 group!
    w = BrickWorld(catalog)
    w.try_place("3032", 72, catalog.place_bottom_at("3032", 0.0, -24.0, 140.0, ROT_Y90), "base")
    w.try_place("3032", 72, catalog.place_bottom_at("3032", 0.0, -32.0, 140.0, ROT_Y90), "base")
    h = build_hinged_fastback_glass(w, 150.0, -40.0, 40, 15, 0, tilt_deg=14.0, include_header=True)
    assert h is not None and len(h["placed"]) == 6
    chk = w.check()
    assert chk.overlaps == 0 and chk.groups == 1 and chk.stands

    # 2. Compiled flagship cars use exact human canopies, flush roofs, smooth sills, hinged glass, and 61678/60477 C-pillars!
    checks = [
        ("1985 Lamborghini Countach LP5000 QV in white with rear wing", "65633", False, False, True, False, True),
        ("Audi R8 V10 supercar in white with contrasting black sideblades", "65632", True, True, True, False, False),
        ("Porsche 911 GT3 RS in white with tall track rear wing", "65632", True, True, True, False, True),
        ("1965 Ford Mustang Shelby GT350R fastback in dark blue with white racing stripes", "92583", False, True, False, True, False),
        ("1987 Ferrari F40 supercar in red with rear wing and slotted louvers", "65633", False, False, True, False, True),
    ]
    for prompt, exp_ws, exp_69729, exp_hinge, exp_61678, exp_60477, exp_wing in checks:
        spec = plan_vehicle_spec(prompt)
        frame = compile_vehicle(w, spec)
        c = w.check()
        assert c.overlaps == 0 and c.groups == 1 and c.stands, f"Physics failed on {spec.title}: {c}"
        parts = {b.part for b in w.bricks}
        assert exp_ws in parts, f"{spec.title} missing canopy {exp_ws}"
        assert ("69729" in parts) == exp_69729, f"{spec.title} 69729 mismatch"
        assert ({"3937", "3938", "60581", "15207"}.issubset(parts)) == exp_hinge, f"{spec.title} hinged glass mismatch"
        if exp_61678:
            assert "61678" in parts, f"{spec.title} missing 61678 curved flying buttress"
        if exp_60477:
            assert "60477" in parts, f"{spec.title} missing 60477 sloped fastback C-pillar"
        if exp_wing:
            assert any(b.region == "rear_wing" for b in w.bricks), f"{spec.title} missing rear wing"

        # Guarantee ZERO floating box-lid bricks stacked above `65632` (`-104`) or `65633` (`-96`)!
        if exp_ws in ("65632", "65633"):
            z_f, z_r = frame["z_ws_front"], frame["z_ws_rear"]
            y_flush = frame["y_roof_actual"]
            for b in w.bricks:
                if b.part == exp_ws or b.region in ("rear_wing", "roof_accessory"):
                    continue
                wb = catalog.world_bbox(b.part, b.matrix)
                if wb[5] > z_f + 2.0 and wb[2] < z_r - 2.0:
                    assert wb[1] >= y_flush - 2.0, f"{spec.title} has brick {b.part} protruding above canopy flush {y_flush}: {wb[1]}"
            # Guarantee ZERO studded door-sill plates directly under `65632`/`65633` side glass!
            for b in w.bricks:
                if b.region == "doors_flank" and abs(abs(b.matrix[0, 3]) - 50.0) < 5.0:
                    wb = catalog.world_bbox(b.part, b.matrix)
                    if abs(wb[4] - (-56.0)) < 1.5 and (z_f <= b.matrix[2, 3] <= z_r):
                        assert b.part not in {"3024", "3023", "3623", "3710", "3666"}, f"{spec.title} exposed door sill stud under canopy: {b.part}"
