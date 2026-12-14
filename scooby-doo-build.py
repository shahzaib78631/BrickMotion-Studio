#!/usr/bin/env python3
"""
Scooby-Doo (from MOC-182827) reverse-engineered LDraw builder — V3.
Uses ONLY parts available in ldcad_parts_bin_moc-182827-scooby-doo.pbg.

LDraw coordinate convention:
  +X = Scooby's LEFT (viewer's right when facing Scooby)
  -X = Scooby's RIGHT (viewer's left when facing Scooby)
  +Y = DOWN (floor is Y = 0; negative Y goes UP, 8 LDU = 1 plate, 24 LDU = 1 brick)
  -Z = FRONT (Scooby's nose points toward -Z)
  +Z = BACK (Scooby's tail is at +Z)
"""
import math
import re
import sys
from collections import Counter

PBG_PATH = "/Users/mac/.t3/userdata/attachments/95ee2e66-dc19-4110-8b8c-941898d3866f-a33310c4-9c49-4b68-b8ac-48195c62df8e-pbg.pbg"

BLACK = 0
WHITE = 15
TAN = 19
BROWN = 70     # Reddish Brown
BLO = 191      # Bright Light Orange (collar tag)
AZURE = 322    # Medium Azure (collar)

I = (1, 0, 0, 0, 1, 0, 0, 0, 1)

def mmul(A, B):
    return (
        A[0]*B[0] + A[1]*B[3] + A[2]*B[6],
        A[0]*B[1] + A[1]*B[4] + A[2]*B[7],
        A[0]*B[2] + A[1]*B[5] + A[2]*B[8],
        A[3]*B[0] + A[4]*B[3] + A[5]*B[6],
        A[3]*B[1] + A[4]*B[4] + A[5]*B[7],
        A[3]*B[2] + A[4]*B[5] + A[5]*B[8],
        A[6]*B[0] + A[7]*B[3] + A[8]*B[6],
        A[6]*B[1] + A[7]*B[4] + A[8]*B[7],
        A[6]*B[2] + A[7]*B[5] + A[8]*B[8],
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

FACE_FRONT = rx(90)   # local -Y (top) -> -Z (front), local +Z -> -Y (up)
FACE_BACK  = rx(-90)  # local -Y (top) -> +Z (back)
FACE_LEFT  = rz(90)   # local -Y (top) -> +X (left),  local +X -> +Y (down), local +Z -> +Z
FACE_RIGHT = rz(-90)  # local -Y (top) -> -X (right), local +X -> -Y (up),   local +Z -> +Z

steps = []
def step(name, *pieces):
    steps.append((name, pieces))

def p(part, color, x, y, z, m=I):
    return (part, color, x, y, z, m)

# ============================================================================
# V3 SCOOBY-DOO GEOMETRY (floor Y = 0, facing -Z, centerline X = 0)
# ============================================================================

# --- STEP 1: Compact Torso Core (Z in [-16, +44], X in [-20, +20]) ---
step(
    "Torso internal core",
    # Base belly plates at Y = -24..-16
    p("3020", BROWN, 0, -24, 14, ry(90)),             # 2x4 along Z: X[-20,20], Z[-26,+54]
    p("3022", BROWN, 0, -32, 0),                      # 2x2 plate Z[-20,20]
    p("3023b", BROWN, 0, -32, 30),                    # 1x2 plate Z[20,40]
    # Internal SNOT bricks (hidden completely behind shoulders & circular haunches)
    p("22885", TAN,  10, -72, 4, ry(-90)),            # left front SNOT studs -> +X
    p("22885", TAN, -10, -72, 4, ry(90)),             # right front SNOT studs -> -X
    p("32952", BROWN,  10, -72, 32, ry(-90)),         # left rear SNOT studs -> +X
    p("32952", BROWN, -10, -72, 32, ry(90)),          # right rear SNOT studs -> -X
    # Front chest SNOT mount facing -Z (tucked back so Scooby tag hangs cleanly in front!)
    p("11211", BROWN, 0, -56, -6, I),                 # Z[-16,+4], side studs at Z=-20..-16
    p("99781", BROWN, 0, -72, -6, I),                 # upper chest bracket facing -Z
)

# --- STEP 2: Curved Chest (flows cleanly under the collar & behind the hanging tag) ---
step(
    "Curved chest",
    p("15068", BROWN, 0, -44, -14, mmul(rx(90), ry(180))),   # smooth upper chest curve
    p("15068", BROWN, 0, -28, -10, mmul(rx(90), ry(180))),   # lower chest tucking into belly
)

# --- STEP 3: Upper Back, Rump & Upright Curved Tail ---
step(
    "Back and tail",
    p("15068", BROWN, 0, -72, 22, ry(180)),                  # upper back curving down toward rear
    p("11477", BROWN, -10, -64, 42, ry(180)),                # rear rump right
    p("11477", BROWN,  10, -64, 42, ry(180)),                # rear rump left
    # Tail: 50950 (3x1 curved slope, Y[0,24], Z[-30,30]) upright behind rump, curving up & back
    # With rx(90): local +Y -> +Z (thick back of tail at +Z), local -Y (flat underside) -> -Z (faces forward!)
    # High end of 50950 curves gracefully up to Y = -92!
    p("50950", BROWN, 0, -64, 52, mmul(rx(90), ry(180))),
)

# --- STEP 4: Left & Right Front Legs + Shoulders + Black Spots + Front Paws ---
def front_leg(side):
    sx = side
    m_out = FACE_LEFT if side == 1 else FACE_RIGHT
    # Smooth outer toe faces outward (m_out); inner toe faces inward (parallel, 1 stud wide total)
    toe_out = FACE_LEFT if side == 1 else FACE_RIGHT
    toe_in  = FACE_RIGHT if side == 1 else FACE_LEFT
    return [
        # Side shoulder plate backing flush against torso (X = +-20..+-28)
        p("3022", BROWN, sx * 20, -48, 4, m_out),
        # Upper shoulder curved slope (11477) sloping OUTWARD & DOWNWARD from spine (no front overhang!)
        p("11477", BROWN, sx * 22, -60, 0, ry(-90 * sx)),
        # Black 1x1 cheese slope spot flush on upper-back shoulder right behind 11477
        p("54200", BLACK, sx * 22, -62, 16, ry(-90 * sx)),
        # Black 1x1 round tile spot on outer shoulder (X = +-28..+-36)
        p("98138", BLACK, sx * 28, -46, 2, m_out),
        # Vertical lower front leg: 11477 facing forward (-Z), cleanly aligned above front paw
        p("11477", BROWN, sx * 24, -26, -8, mmul(rx(90), ry(180))),
        # Front paw resting on Y = 0: two vertical 24246 toes side-by-side (smooth side OUTWARD!)
        # With FACE_LEFT (rz(90)): local +Y -> -X (so origin at sx*32 puts outer smooth face at sx*32, inner at sx*24)
        # With FACE_RIGHT (rz(-90)): local +Y -> +X (origin at sx*32 puts outer smooth face at sx*32, inner at sx*24)
        p("24246", BROWN, sx * 32, -10, -20, toe_out),       # outer toe, smooth face outward!
        p("24246", BROWN, sx * 18, -10, -20, toe_in),        # inner toe, smooth face inward!
        # Ankle bracket connecting vertical leg to front paw
        p("36840", BROWN, sx * 25, -16, -12, I),
    ]

step("Front legs and paws", *front_leg(1), *front_leg(-1))

# --- STEP 5: Left & Right Hind Haunches (perfect closed 2x2 circle) + Rear Paws ---
def hind_leg(side):
    sx = side
    m_out = FACE_LEFT if side == 1 else FACE_RIGHT
    toe_out = FACE_LEFT if side == 1 else FACE_RIGHT
    toe_in  = FACE_RIGHT if side == 1 else FACE_LEFT
    hz = 32
    hy = -34
    if side == 1:
        q_ul = mmul(m_out, ry(90))    # top-front (-Y, -Z)
        q_ur = mmul(m_out, ry(180))   # top-back  (-Y, +Z)
        q_dr = mmul(m_out, ry(270))   # bot-back  (+Y, +Z)
        q_dl = mmul(m_out, ry(0))     # bot-front (+Y, -Z)
    else:
        q_ul = mmul(m_out, ry(0))     # top-front (-Y, -Z)
        q_ur = mmul(m_out, ry(270))   # top-back  (-Y, +Z)
        q_dr = mmul(m_out, ry(180))   # bot-back  (+Y, +Z)
        q_dl = mmul(m_out, ry(90))    # bot-front (+Y, -Z)
    return [
        # 2x2 backing plate on side of rear torso
        p("3022", BROWN, sx * 20, hy, hz, m_out),
        # 4 quarter-round tiles forming a perfect closed 2x2 circle
        p("25269", BROWN, sx * 28, hy - 10, hz - 10, q_ul),
        p("25269", BROWN, sx * 28, hy - 10, hz + 10, q_ur),
        p("25269", BROWN, sx * 28, hy + 10, hz + 10, q_dr),
        p("25269", BROWN, sx * 28, hy + 10, hz - 10, q_dl),
        # Rear paw resting on Y = 0 (two vertical 24246 toes, tucked right under haunch)
        p("24246", BROWN, sx * 32, -10, 22, toe_out),
        p("24246", BROWN, sx * 18, -10, 22, toe_in),
        p("36840", BROWN, sx * 25, -16, 30, I),
    ]

step("Hind haunches and rear paws", *hind_leg(1), *hind_leg(-1))

# --- STEP 6: Collar, Scooby Tag & Neck ---
step(
    "Collar, tag and neck",
    # Medium Azure 2x2 collar at Y = -80..-72, Z in [-20, +20]
    p("11476", AZURE, 0, -80, -10, I),           # 1x2 plate w/ clip facing -Z (clip at Z=-24..-20)
    p("3023b", AZURE, 0, -80,  10, I),           # 1x2 plate behind it
    # Bright Light Orange Scooby tag (26047) hanging cleanly IN FRONT of the chest!
    p("26047", BLO, 0, -72, -32, rx(90)),        # round top clipped at Y=-72, U-handle hangs down to -46!
    # Neck: 2 plates of 2x2 Reddish Brown above collar (Y = -96..-80)
    p("3022", BROWN, 0, -88, 0, I),
    p("3022", BROWN, 0, -96, 0, I),
)

# --- STEP 7: Head Core, Snout, Nose, Eyes, Eyebrow Rail & Skull ---
step(
    "Head, snout, eyes and skull",
    # Chin / jaw under snout: 2x 24201 inverted curved slope (thin at -Z, thick at +Z)
    p("24201", BROWN, -10, -96, -30, I),
    p("24201", BROWN,  10, -96, -30, I),
    # Snout block (2 studs wide, protrudes 1 stud in front of eyes: Z = -40..-20)
    p("3022", BROWN, 0, -104, 0, I),             # head base Z[-20,+20]
    p("3023b", BROWN, 0, -104, -30, I),          # snout lower plate Z[-40,-20]
    p("3023b", BROWN, 0, -112, -30, I),          # snout upper plate Z[-40,-20]
    p("3069b", BROWN, 0, -120, -30, I),          # smooth 1x2 tile on top of snout
    # Centered stud on front of snout (15573 jumper plate flush at Z = -48..-40)
    p("15573", BROWN, 0, -108, -46, FACE_FRONT),
    # Black Nose (24246 half-circle tile, flat top UP, rounded bottom DOWN, Z = -54..-46)
    p("24246", BLACK, 0, -108, -54, FACE_FRONT),
    # Eye mount: 11211 (1x2 brick with 2 side studs facing -Z) at Y = -136..-112, Z = -20..0
    p("11211", BROWN, 0, -136, -10, I),
    # Eyes: 2x White 98138p2e round tiles flush on front of 11211 (Z = -28..-20)
    # Rotate left eye 180° around local Y so both pupils look slightly inward/forward!
    p("98138p2e", WHITE, -10, -124, -28, mmul(FACE_FRONT, ry(0))),
    p("98138p2e", WHITE,  10, -124, -28, mmul(FACE_FRONT, ry(270))),
    # Eyebrow ledge directly above eyes: 32028 (Plate 1x2 with Door Rail facing -Z)
    p("32028", BROWN, 0, -144, -10, I),
    # Skull top curved slope (15068 2x2 curved slope) curving cleanly back from eyebrow
    p("15068", BROWN, 0, -144, 0, I),
    # Back of head core (Z = 0..+20, Y = -136..-104)
    p("3023b", BROWN, 0, -112, 10, I),
    p("3023b", BROWN, 0, -120, 10, I),
    p("3023b", BROWN, 0, -128, 10, I),
    p("3023b", BROWN, 0, -136, 10, I),
    # Smooth cheeks flanking the head (curved slopes flush against X = +-20)
    p("11477", BROWN,  20, -116, 0, mmul(FACE_LEFT, ry(180))),
    p("11477", BROWN, -20, -116, 0, mmul(FACE_RIGHT, ry(180))),
)

# --- STEP 8: Ears (left & right — matching the reference photo's vertical ring + cheese tip!) ---
def ear(side):
    sx = side
    return [
        # Small clip tile (15712) at lower ear base on side of head (X = +-20, Y = -136, Z = 10)
        p("15712", BROWN, sx * 22, -134, 10, ry(90 * sx)),
        # Clip light ring (4081b) oriented so the hollow ring faces SIDEWAYS (+-X) right above the clip!
        # 4081b local: plate Y[0,8], ring at Z[-28,-10] with hole axis along X!
        # So with I (identity): ring hole axis IS ALREADY along X (faces sideways +-X)!!
        # Rotate rx(90) -> ring is at Y[-28,-10] (UP!) and hole axis STILL along X (faces sideways +-X)!!
        p("4081b", BROWN, sx * 24, -136, 10, rx(90)),
        # Pointed ear tip (54200 cheese slope) sitting directly ON TOP of 4081b, high back (+Z), sloping down toward front (-Z)!
        p("54200", BROWN, sx * 24, -158, 10, I),
    ]

step("Ears", *ear(1), *ear(-1))

# ============================================================================
# Inventory validation against PBG
# ============================================================================
inv = {}
with open(PBG_PATH) as f:
    for line in f:
        m = re.match(r'^(\S+)\.dat:.*\[color=(\d+)\]\s*\[count=(\d+)\]', line.strip())
        if m:
            inv[(m.group(1), int(m.group(2)))] = int(m.group(3))

used = Counter()
for _, pieces in steps:
    for part, c, *_ in pieces:
        used[(part, c)] += 1

errors = []
for (part, c), cnt in sorted(used.items()):
    avail = inv.get((part, c), 0)
    if cnt > avail:
        errors.append(f"  OVERFLOW: {part}.dat color={c}: used {cnt}, available {avail}")

if errors:
    print("INVENTORY ERRORS:")
    for e in errors:
        print(e)
else:
    print(f"Inventory OK! {sum(used.values())} pieces used (all within PBG counts).")

# ============================================================================
# Write MPD
# ============================================================================
def fmt(v):
    if abs(v) < 1e-6:
        return "0"
    return str(int(round(v))) if abs(v - round(v)) < 1e-6 else f"{v:g}"

out_path = sys.argv[1] if len(sys.argv) > 1 else "scooby-doo.mpd"
out = [
    "0 FILE scooby-doo.ldr",
    "0 Scooby-Doo (reverse-engineered from MOC-182827)",
    "0 Name: scooby-doo.ldr",
    "0 Author: BrickMotion",
    "",
]
for i, (name, pieces) in enumerate(steps, 1):
    out.append(f"0 // Step {i}: {name}")
    for part, c, x, y, z, m in pieces:
        out.append(f"1 {c} {fmt(x)} {fmt(y)} {fmt(z)} " + " ".join(fmt(v) for v in m) + f" {part}.dat")
    out.append("0 STEP")

with open(out_path, "w") as f:
    f.write("\n".join(out) + "\n")
print(f"Wrote {out_path}: {len(steps)} steps, {sum(len(s[1]) for s in steps)} pieces")
