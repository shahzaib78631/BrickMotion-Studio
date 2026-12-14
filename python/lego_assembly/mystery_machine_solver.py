#!/usr/bin/env python3
"""
Phase 3 (V2 — Closed-Loop Refined): 4-LDU Grid-Locked, .pbg-Constrained Mystery Machine
SNOT Assembler + Native `bm` Structural Certification + `bmshot --aov` 2-View Verification.

Uses ONLY parts strictly within `ldcad_parts_bin_moc-182827-scooby-doo.pbg`.
"""
from __future__ import annotations

import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import List, Tuple

import torch

REPO_ROOT = Path("/Users/mac/Projects/BrickMotion-Studio")
PBG_PATH = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg")
REF_FRONT = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-e34734dc-ee9a-4b19-9d95-3d9fc1ea84ee.png")
REF_BACK = Path("/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-245d3314-7b6f-40f2-a51c-c1295f8960df.png")

sys.path.insert(0, str(REPO_ROOT / "python/lego_assembly"))
sys.path.insert(0, str(REPO_ROOT / "python/lego_perception"))

from verifier import score_visual_and_seams, verify_structure
from train_normal_seam_net import DEVICE, LegoNormalSeamNet

BLACK, BLUE, PINK, TAN, ORANGE, LIME = 0, 1, 5, 19, 25, 27
T_RED, T_CLR, LBG, SILVER, AZURE = 36, 47, 71, 179, 322

I = (1, 0, 0, 0, 1, 0, 0, 0, 1)

def mmul(A, B):
    return tuple(
        A[r * 3 + 0] * B[0 + c] + A[r * 3 + 1] * B[3 + c] + A[r * 3 + 2] * B[6 + c]
        for r in range(3) for c in range(3)
    )

def rx(deg):
    r = math.radians(deg)
    c, s = round(math.cos(r), 6), round(math.sin(r), 6)
    return (1, 0, 0, 0, c, -s, 0, s, c)

def ry(deg):
    r = math.radians(deg)
    c, s = round(math.cos(r), 6), round(math.sin(r), 6)
    return (c, 0, s, 0, 1, 0, -s, 0, c)

def rz(deg):
    r = math.radians(deg)
    c, s = round(math.cos(r), 6), round(math.sin(r), 6)
    return (c, -s, 0, s, c, 0, 0, 0, 1)

FACE_FRONT = rx(90)   # local -Y (top) -> -Z (front)
FACE_BACK  = rx(-90)  # local -Y (top) -> +Z (back)
FACE_LEFT  = rz(90)   # local -Y (top) -> +X (left)
FACE_RIGHT = rz(-90)  # local -Y (top) -> -X (right)


def build_mystery_machine(out_mpd: Path) -> None:
    steps: List[Tuple[str, List[Tuple]]] = []
    def step(name, *pieces):
        steps.append((name, list(pieces)))
    def p(part, color, x, y, z, m=I):
        return (part, color, x, y, z, m)

    # ========================================================================
    # 6-STUD-WIDE x 9-STUD-LONG MYSTERY MACHINE (V2 — Closed-Loop Refined)
    # ========================================================================

    # --- STEP 1: Chassis Base & Technic Wheel Axle Mounts (zero overlap!) ---
    step(
        "Chassis base and Technic wheel mounts",
        # Central 4x4 + front/rear 2x4 chassis floor at Y = -8..0
        p("3031", AZURE, 0, -8,   0, I),                # 4x4 plate X[-40,40], Z[-40,40]
        p("3020", LBG,   0, -8, -60, I),                # 2x4 plate Z[-80,-40]
        p("3020", LBG,   0, -8,  60, I),                # 2x4 plate Z[40,80]
        # 4x Technic 1x2 axle-hole bricks (32064c) at Y = -32..-8, X = +-30, Z = +-40
        p("32064c", AZURE,  30, -32, -40, ry(90)),
        p("32064c", AZURE, -30, -32, -40, ry(90)),
        p("32064c", AZURE,  30, -32,  40, ry(90)),
        p("32064c", AZURE, -30, -32,  40, ry(90)),
        # Central spine bricks (X in [-20,+20], Y = -32..-8)
        p("3001", AZURE, 0, -32, -40, ry(90)),          # Z[-80,0]
        p("3001", AZURE, 0, -32,  40, ry(90)),          # Z[0,80]
    )

    # --- STEP 2: Front & Rear SNOT Core (22885 LBG bricks, non-overlapping!) ---
    step(
        "Front and rear SNOT core",
        # Front SNOT wall (Z = -80..-60, Y = -48..-8): 3x 22885 facing -Z
        p("22885", LBG, -40, -48, -70, I),
        p("22885", LBG,   0, -48, -70, I),
        p("22885", LBG,  40, -48, -70, I),
        # Rear SNOT wall (Z = +60..+80, Y = -48..-8): 3x 22885 facing +Z
        p("22885", LBG, -40, -48,  70, ry(180)),
        p("22885", LBG,   0, -48,  70, ry(180)),
        p("22885", LBG,  40, -48,  70, ry(180)),
        # Mid-body tie plates sitting cleanly ABOVE Technic bricks at Y = -40..-32 (zero overlap!)
        p("3795", AZURE, -20, -40, 0, ry(90)),          # X[-40,0], Z[-60,60]
        p("3795", AZURE,  20, -40, 0, ry(90)),          # X[0,40],  Z[-60,60]
        p("3020", LBG,     0, -48, -40, I),             # Y = -48..-40
        p("3020", LBG,     0, -48,  40, I),             # Y = -48..-40
    )

    # --- STEP 3: 4 Wheel Arches (18974 at Y=-60!) & 4 Wheels (properly seated!) ---
    step(
        "Wheel arches and 4 wheels",
        # 4x Medium Azure mudguards (18974) raised cleanly to Y = -58 so bottom clears floor!
        p("18974", AZURE,  40, -58, -40, ry(-90)),
        p("18974", AZURE, -40, -58, -40, ry(90)),
        p("18974", AZURE,  40, -58,  40, ry(-90)),
        p("18974", AZURE, -40, -58,  40, ry(90)),
        # 4x Wheels + Pins + Lime Hubcaps + Orange Center Caps (proudly visible inside arches!)
        *[
            item
            for sx in (1, -1)
            for sz in (-40, 40)
            for m_out in (FACE_LEFT if sx == 1 else FACE_RIGHT,)
            for item in (
                p("43093", BLUE,   sx * 42, -20, sz, ry(90 * sx)),
                p("72206", SILVER, sx * 50, -20, sz, ry(90 * sx)),
                p("15535", LIME,   sx * 58, -20, sz, m_out),
                p("24866", ORANGE, sx * 64, -20, sz, m_out),
            )
        ],
    )

    # --- STEP 4: Flush Front & Rear SNOT Facades ---
    step(
        "Front and rear SNOT facades",
        # Flush 6-stud Front Bumper (LBG at Z = -88..-80, Y = -18): 11477 + 3069b + 11477!
        p("11477", LBG, -40, -18, -88, mmul(FACE_FRONT, ry(90))),
        p("3069b", LBG,   0, -18, -88, FACE_FRONT),
        p("11477", LBG,  40, -18, -88, mmul(FACE_FRONT, ry(-90))),
        # Front Azure face behind lights & spare tire (1x6 Azure plate)
        p("3666", AZURE, 0, -38, -88, FACE_FRONT),
        # Front headlights (2x Trans-Clear 98138)
        p("98138", T_CLR, -50, -38, -96, FACE_FRONT),
        p("98138", T_CLR,  50, -38, -96, FACE_FRONT),
        # Front spare tire (Lime 4032a + Lime 15535 + Orange 24866)
        p("4032a", LIME,   0, -38, -96, FACE_FRONT),
        p("15535", LIME,   0, -38, -104, FACE_FRONT),
        p("24866", ORANGE, 0, -38, -110, FACE_FRONT),
        # Rear bumper (LBG 1x6 tile 6636 at Z = +88, Y = -18)
        p("6636",  LBG,    0, -18,  88, FACE_BACK),
        # Rear Azure face + Trans-Red taillights (2x 98138)
        p("3666",  AZURE,  0, -38,  88, FACE_BACK),
        p("98138", T_RED, -50, -38,  96, FACE_BACK),
        p("98138", T_RED,  50, -38,  96, FACE_BACK),
        # Rear Lime horizontal stripe + 2x Lime quarter-round corners (25269)
        p("3666",  LIME,   0, -56,  88, FACE_BACK),
        p("25269", LIME, -50, -46,  94, mmul(FACE_BACK, ry(180))),
        p("25269", LIME,  50, -46,  94, mmul(FACE_BACK, ry(270))),
    )

    # --- STEP 5: Lime Hood, Beltline Stripe & 4 Dark Pink Flowers ---
    step(
        "Lime hood, beltline stripe and 4 pink flowers",
        # Front Lime Hood: 3x 85984 (1x2 30° slopes, Y[-16,0]) sitting cleanly at Y = -48..-64, Z = -70!
        p("85984", LIME, -40, -48, -70, I),
        p("85984", LIME,   0, -48, -70, I),
        p("85984", LIME,  40, -48, -70, I),
        # Side Lime beltline + 4x 4070 headlight bricks + 4x 3742 Pink flowers (zero front overhang!)
        *[
            item
            for sx in (1, -1)
            for m_out in (FACE_LEFT if sx == 1 else FACE_RIGHT,)
            for item in (
                # Front flower (Z = -50, Y = -60)
                p("4070", LIME, sx * 50, -72, -50, ry(-90 * sx)),
                p("3742", PINK, sx * 60, -60, -50, m_out),
                # Rear flower (Z = +30, Y = -60)
                p("4070", LIME, sx * 50, -72,  30, ry(-90 * sx)),
                p("3742", PINK, sx * 60, -60,  30, m_out),
                # Lime beltline plates cleanly between Z = -40 and Z = +80
                p("3666", LIME, sx * 50, -56, -10, ry(90)),
                p("3710", LIME, sx * 50, -56,  60, ry(90)),
                # Azure stripe plate right above beltline (uses 3666 x2 total -> total 3666 Azure = 4!)
                p("3666",  AZURE, sx * 50, -64,  10, ry(90)),
                p("3023b", AZURE, sx * 50, -64, -50, ry(90)),
            )
        ],
    )

    # --- STEP 6: Cabin (Black Windshield 3x 3039, Lime Side Panels, SNOT Curved Rear Back!) ---
    step(
        "Windshield, cabin sides and SNOT curved rear back",
        # Internal cabin core bricks (Y = -96..-48)
        p("3003",  LIME,  -20, -72, -20, I),
        p("3003",  LIME,   20, -72, -20, I),
        p("3009",  AZURE,   0, -72,  20, I),
        p("22885", TAN,   -20, -96,  40, ry(180)),      # rear upper SNOT studs facing +Z for curved back!
        p("22885", TAN,    20, -96,  40, ry(180)),
        # Black Windshield: 3x 3039 (2x2 45° slopes) at Y = -88..-64, Z = -50 (sits flush on hood!)
        p("3039", BLACK, -40, -88, -50, I),
        p("3039", BLACK,   0, -88, -50, I),
        p("3039", BLACK,  40, -88, -50, I),
        # Side Lime upper panels (3010 1x4 bricks at Y = -88..-64, Z = +10)
        p("3010", LIME,   50, -88,  10, ry(90)),
        p("3010", LIME,  -50, -88,  10, ry(90)),
        # Front Azure side pillars behind windshield (3005 1x1 bricks at Z = -30, Y = -88..-64)
        p("3005", AZURE,  50, -88, -30, I),
        p("3005", AZURE, -50, -88, -30, I),
        # Rear SNOT curved back: 3x 15068 (Medium Azure 2x2 curved slopes) facing +Z, curving UP into roof!
        p("15068", AZURE, -40, -76,  72, mmul(FACE_BACK, ry(180))),
        p("15068", AZURE,   0, -76,  72, mmul(FACE_BACK, ry(180))),
        p("15068", AZURE,  40, -76,  72, mmul(FACE_BACK, ry(180))),
    )

    # --- STEP 7: Clean Flush Roof & Light Bluish Gray Roof Rack ---
    step(
        "Roof tiles and LBG roof rack",
        # Roof plates at Y = -96..-88 (sits directly on windshield & cabin walls!)
        p("3020", AZURE,   0, -96, -30, I),
        p("3021", AZURE, -30, -96,  10, ry(90)),
        p("3021", AZURE,  30, -96,  10, ry(90)),
        p("3021", AZURE,   0, -96,  30, I),
        # Smooth Medium Azure roof tiles at Y = -104..-96 (flush, zero overhang!)
        p("6636", AZURE,   0, -104, -40, I),            # front brow 1x6 tile right above windshield
        p("6636", AZURE,   0, -104,  50, I),            # rear 1x6 tile meeting curved back
        p("2431", AZURE,   0, -104,   0, ry(90)),       # center 1x4 tile
        p("3069b", AZURE, -50, -104,  0, ry(90)),       # outer right 1x2 tile
        p("3069b", AZURE,  50, -104,  0, ry(90)),       # outer left 1x2 tile
        # Light Bluish Gray Roof Rack: 4x 3024 (1x1 LBG plates) + 2x 6636 (1x6 LBG tiles)!
        p("3024", LBG, -30, -104, -20, I),
        p("3024", LBG, -30, -104,  30, I),
        p("3024", LBG,  30, -104, -20, I),
        p("3024", LBG,  30, -104,  30, I),
        p("6636", LBG, -30, -112,   5, ry(90)),
        p("6636", LBG,  30, -112,   5, ry(90)),
    )

    # Strict .pbg Inventory Validation
    inv = {}
    for ln in PBG_PATH.read_text().splitlines():
        m = re.match(r"^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]", ln.strip())
        if m:
            inv[(m.group(1), int(m.group(2)))] = int(m.group(3))

    used = Counter()
    for _, pieces in steps:
        for part, c, *_ in pieces:
            used[(part, c)] += 1

    overflows = [(part, c, cnt, inv.get((part, c), 0)) for (part, c), cnt in used.items() if cnt > inv.get((part, c), 0)]
    if overflows:
        print("INVENTORY OVERFLOWS:")
        for part, c, cnt, av in overflows:
            print(f"  {part}.dat color={c}: used {cnt}, available {av}")
    else:
        print(f"Inventory OK! {sum(used.values())} pieces used (100% strictly within .pbg counts)")

    def fmt(v: float) -> str:
        if abs(v) < 1e-6:
            return "0"
        return str(int(round(v))) if abs(v - round(v)) < 1e-6 else f"{v:g}"

    out = [
        "0 FILE mystery-machine.ldr",
        "0 Mystery Machine (Phase 3 V2 4-LDU SNOT Assembly, .pbg-verified)",
        "0 Name: mystery-machine.ldr",
        "0 Author: BrickMotion Phase 3",
        "",
    ]
    for i, (name, pieces) in enumerate(steps, 1):
        out.append(f"0 // Step {i}: {name}")
        for part, c, x, y, z, m in pieces:
            out.append(f"1 {c} {fmt(x)} {fmt(y)} {fmt(z)} " + " ".join(fmt(v) for v in m) + f" {part}.dat")
        out.append("0 STEP")
    out_mpd.write_text("\n".join(out) + "\n")
    print(f"Wrote {out_mpd}: {len(steps)} steps, {sum(len(s[1]) for s in steps)} pieces")


def main() -> None:
    out_mpd = REPO_ROOT / "mystery-machine.mpd"
    build_mystery_machine(out_mpd)

    rep = verify_structure(out_mpd)
    print("\n=== Native C++ `bm` Structural Certification ===")
    print(f"  Pieces:      {rep.num_pieces}")
    print(f"  Attached:    {rep.attached_pieces}/{rep.num_pieces} ({rep.attached_pct:.1f}%) in {rep.num_groups} group(s)")
    print(f"  Overlaps:    {rep.num_overlaps}")
    print(f"  Stands:      {'YES' if rep.stands else 'NO'} (unsupported: {rep.unsupported_count})")

    net = LegoNormalSeamNet(base=32).to(DEVICE)
    net.load_state_dict(torch.load(REPO_ROOT / "output/lego_normal_seam_net.pt", map_location=DEVICE, weights_only=True))
    net.eval()

    print("\n=== 2-View `bmshot` Visual & Seam-Edge Verification ===")
    m_front = score_visual_and_seams(
        out_mpd, REF_FRONT, azimuth_rad=-0.73, elevation_rad=0.28, fov_deg=28.0,
        seam_net=net, compare_out=REPO_ROOT / "output/phase3_van_front_verify.png",
    )
    print(f"  Front-Left View: {m_front}")

    m_back = score_visual_and_seams(
        out_mpd, REF_BACK, azimuth_rad=2.41, elevation_rad=0.28, fov_deg=28.0,
        seam_net=net, compare_out=REPO_ROOT / "output/phase3_van_back_verify.png",
    )
    print(f"  Rear-Right View: {m_back}")


if __name__ == "__main__":
    main()
