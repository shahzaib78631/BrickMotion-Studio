"""Build native/data/car8/colours.json from local OMR + BrickNet models plus verified modern LEGO Speed Champions colours.

Usage: python3 python/car8/colour_table.py [--data-dir ../BrickMotion-Data] [--out native/data/car8/colours.json]
"""
import argparse
import glob
import json
import os
from collections import defaultdict

# Common automotive LEGO body colours (LDraw codes):
# 0 Black, 1 Blue, 4 Red, 14 Yellow, 15 White, 19 Tan, 25 Orange, 27 Lime, 28 Dark Tan,
# 70 Reddish Brown, 71 Light Bluish Gray, 72 Dark Bluish Gray, 179 Flat Silver,
# 272 Dark Blue, 288 Dark Green, 297 Pearl Gold, 320 Dark Red, 378 Sand Green
COMMON_BODY = [0, 1, 4, 14, 15, 19, 25, 27, 28, 70, 71, 72, 179, 272, 288, 297, 320]
COMMON_TILES = COMMON_BODY + [36, 40, 46, 47, 57, 321, 322, 330, 378, 379]
TRANS_LENS = [33, 34, 36, 40, 41, 46, 47, 57]

# Verified modern Speed Champions / LEGO production colour additions for parts newer than the OMR snapshot.
MODERN_VERIFIED = {
    "65634": [0, 71, 72],  # Car Base 6x12 Speed Champions
    "65635": [0, 71, 72],  # Plate 2x6 with side bricks and axle hole
    "18974": [0, 1, 4, 14, 15, 19, 25, 27, 71, 72, 272, 288, 320],
    "35789": [0, 1, 4, 14, 15, 19, 25, 27, 71, 72, 272, 288, 320],
    "3387": [0, 1, 4, 14, 15, 19, 25, 27, 71, 72, 272, 288, 320],
    "1846": [0, 1, 4, 14, 15, 19, 25, 70, 71, 72, 272, 288, 320],
    "65783": [0, 1, 4, 14, 15, 25, 27, 71, 72, 272, 288, 320],
    "66897": [0, 1, 4, 14, 15, 19, 25, 71, 72, 272, 288, 320],
    "50745": [0, 1, 4, 14, 15, 19, 25, 70, 71, 72, 272, 288, 320],
    "66727": [0, 14, 15, 71, 72, 179, 297],
    "18977": [0],
    "18978a": [0, 4, 14, 15, 71, 72, 179, 297],
    "18978b": [0, 4, 14, 15, 71, 72, 179, 297],
    "18979a": [0, 4, 14, 15, 71, 72, 179, 297],
    "18979b": [0, 4, 14, 15, 71, 72, 179, 297],
    "29117a": [0, 4, 14, 15, 71, 72, 179, 297],
    "29117b": [0, 4, 14, 15, 71, 72, 179, 297],
    "55982": [0, 14, 15, 71, 72, 179, 297],
    "50945": [0],
    "50951": [0],
    "58090": [0],
    "92402": [0],
    "56891": [0],
    "3749": [0, 1, 71, 72, 19],
    "65633": [40, 41, 47],  # Canopy 6x6x1.33
    "65735": [40, 41, 47],  # Windscreen 6x6x2
    "65632": [40, 41, 47],  # Windscreen 6x6x1.667
    "3383": [40, 41, 47],   # Windscreen 6x6x1.333 sloped
    "76796": [40, 41, 47],  # Windscreen 4x6x1.333 curved open
    "92583": [40, 41, 47],  # Windscreen 3x6x2
    "62360": [40, 41, 47],  # Windscreen 3x6x1 curved
    "84954": [40, 41, 47],  # Canopy curved
    "29119": COMMON_BODY,
    "29120": COMMON_BODY,
    "5091": COMMON_BODY,
    "5092": COMMON_BODY,
    "80177": COMMON_BODY,
    "80178": COMMON_BODY,
    "65426": COMMON_BODY,
    "65429": COMMON_BODY,
    "79756": COMMON_BODY,
    "79850": COMMON_BODY,
    "79757": COMMON_BODY,
    "49307": COMMON_BODY,
    "80796": COMMON_BODY,
    "3386": [0, 1, 4, 14, 15, 19, 25, 71, 72, 272, 288, 320],
    "28192": COMMON_BODY,
    "77850": COMMON_BODY,
    "69729": COMMON_BODY,  # Tile 2x6
    "35787": COMMON_TILES,
    "22385": COMMON_TILES,
    "24246": COMMON_TILES,
    "25269": COMMON_TILES,
    "1745": COMMON_BODY,
    "1748": COMMON_BODY,
    "35480": COMMON_BODY,
    "33909": COMMON_BODY,
    "34103": COMMON_BODY,
    "36840": [0, 4, 14, 15, 71, 72],
    "36841": [0, 4, 14, 15, 71, 72],
    "73825": [0, 4, 14, 15, 71, 72],
    "79389": [0, 4, 14, 15, 71, 72],
    "99780": [0, 1, 4, 14, 15, 71, 72, 272, 288, 320],
    "99781": [0, 1, 4, 14, 15, 71, 72, 272, 288, 320],
    "44728": [0, 1, 4, 14, 15, 71, 72],
    "99206": [0, 4, 15, 71, 72],
    "99207": [0, 4, 15, 71, 72],
    "41682": [0, 71, 72],
    "65473": COMMON_BODY,
    "49668": [0, 4, 14, 15, 71, 72, 179],
    "15070": [0, 4, 14, 15, 71, 72, 179],
    "24201": COMMON_BODY,
    "24309": COMMON_BODY,
    "32803": COMMON_BODY,
    "15068": COMMON_BODY,
    "11477": COMMON_BODY + TRANS_LENS,
    "93606": COMMON_BODY,
    "50950": COMMON_BODY,
    "61678": COMMON_BODY,
    "85984": COMMON_BODY + TRANS_LENS,
    "54200": COMMON_BODY + TRANS_LENS,
    "61409": COMMON_BODY + TRANS_LENS,
    "30602": COMMON_BODY,
    "47457": COMMON_BODY,
    "2412b": COMMON_BODY + [179, 297],
    "3069b": COMMON_TILES,
    "3070b": COMMON_TILES,
    "3068b": COMMON_TILES,
    "2431": COMMON_TILES,
    "63864": COMMON_TILES,
    "6636": COMMON_TILES,
    "4162": COMMON_TILES,
    "87079": COMMON_TILES,
    "26603": COMMON_TILES,
    "98138": COMMON_TILES,
    "6141": COMMON_TILES,
    "4073": COMMON_TILES,
    "3062b": COMMON_TILES,
    "85861": COMMON_TILES,
    "20482": COMMON_TILES,
    "4589": COMMON_TILES,
    "3829c01": [0, 71, 72, 4, 15, 19],
    "2819": [0, 71, 72, 4, 15, 19],
    "4079": [0, 1, 4, 14, 15, 19, 28, 70, 71, 72, 272, 320],
    "4079b": [0, 1, 4, 14, 15, 19, 28, 70, 71, 72, 272, 320],
    "4592c01": [0, 71, 72, 4, 14, 15],
}


def scan_file(path, colours):
    try:
        with open(path, encoding="utf-8-sig", errors="ignore") as f:
            for line in f:
                if not line.startswith("1 "):
                    continue
                toks = line.split()
                if len(toks) < 15:
                    continue
                try:
                    c = int(toks[1])
                except ValueError:
                    continue
                if c in (16, 24) or c < 0:
                    continue
                part = toks[-1].lower()
                if not part.endswith(".dat"):
                    continue
                bare = part[:-4]
                colours[bare].add(c)
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="../BrickMotion-Data")
    ap.add_argument("--out", default="native/data/car8/colours.json")
    args = ap.parse_args()

    colours = defaultdict(set)
    # Walk local OMR and BrickNet corpora
    scanned = 0
    for pattern in (
        os.path.join(args.data_dir, "omr", "models", "*", "*.mpd"),
        os.path.join(args.data_dir, "omr", "models", "*", "*.ldr"),
        os.path.join(args.data_dir, "bricknet", "models", "*.ldr"),
    ):
        for p in glob.glob(pattern):
            scan_file(p, colours)
            scanned += 1

    # Merge verified modern Speed Champions mouldings
    for part, cols in MODERN_VERIFIED.items():
        colours[part].update(cols)

    out = {
        "_doc": f"Legal (part, LDraw colour) pairs from {scanned} local OMR/BrickNet models + verified modern Speed Champions parts.",
        "parts": {k: sorted(v) for k, v in sorted(colours.items())},
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"Scanned {scanned} files -> {len(out['parts'])} parts written to {args.out}")


if __name__ == "__main__":
    main()
