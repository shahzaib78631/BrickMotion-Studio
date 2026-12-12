"""Split vector LEGO and raster Studio instruction PDFs into auditable evidence.

Vector layout facts this relies on (40859 booklets): main step numbers are 26pt text, section markers
31.6pt, sub-build numbers 16-22pt, part counts "Nx" in small (8pt) text inside pale-blue callout
boxes, and each callout part is its own embedded image. Coordinates are PDF points.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re

import pymupdf

MAIN = (25.4, 26.6)
SECTION = (31.0, 32.2)
SUB = (15.5, 22.5)
BAG_MIN = 40.0  # a bare number this large is the bag on an "open bag N" page (45-47 pt in 40812), never a step label
COUNT_MAX = 12.0
BIG_REPEAT = (30.0, 48.0)  # a whole step's "Nx" printed large at the page corner (40 pt in 40904, 40349, 40271);
                           # ~24 pt counts sit in sub-build panels and are read with the panel (rawimages)
MIN_PART_SIDE = 6.0
CROP_DPI = 300
PICTURE_DPI = 150
NUM = re.compile(r"^\d+$")
COUNT = re.compile(r"^(\d+)x$")
ELEMENT = re.compile(r"^\d{5,8}$")


def _in(size: float, rng: tuple[float, float]) -> bool:
    return rng[0] <= size <= rng[1]


def _center(b) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def _inside(b, r, pad: float = 1.0) -> bool:
    cx, cy = _center(b)
    return r[0] - pad <= cx <= r[2] + pad and r[1] - pad <= cy <= r[3] + pad


def _spans(page) -> list[dict]:
    seen, out = set(), []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                t = s["text"].strip()
                if not t:
                    continue
                key = (t, tuple(round(v) for v in s["bbox"]))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"text": t, "size": s["size"], "bbox": tuple(s["bbox"])})
    return out


def _images(page) -> list[tuple]:
    area = page.rect.width * page.rect.height
    out = []
    for info in page.get_image_info():
        b = tuple(info["bbox"])
        w, h = b[2] - b[0], b[3] - b[1]
        if w <= 0 or h <= 0 or w * h > 0.5 * area:
            continue
        out.append(b)
    return out


def _boxes(page) -> list[tuple]:
    area = page.rect.width * page.rect.height
    out = []
    for d in page.get_drawings():
        if not d.get("fill"):
            continue
        r = d["rect"]
        if r.width < 20 or r.height < 15 or r.width * r.height > 0.6 * area:
            continue
        out.append(((r.x0, r.y0, r.x1, r.y1), tuple(d["fill"])))
    return out


CALLOUT_FILL = (0.70, 0.84, 0.95)


def _callout_fill(fill) -> bool:
    return len(fill) >= 3 and all(abs(a - b) < 0.04 for a, b in zip(fill, CALLOUT_FILL))


def _clip(page, box, dpi: int, path: str) -> None:
    rect = pymupdf.Rect(box) & page.rect
    if rect.is_empty:
        return
    page.get_pixmap(dpi=dpi, clip=rect).save(path)


def _pair_counts(images: list[tuple], counts: list[dict]) -> list[tuple[int, bool]]:
    """Each count goes to at most one image: the nearest image whose centre is above it."""
    pairs = []
    for i, ib in enumerate(images):
        icx, icy = _center(ib)
        for j, c in enumerate(counts):
            ccx, ccy = _center(c["bbox"])
            if ccy > icy:
                pairs.append((math.hypot(ccx - icx, ccy - icy), i, j))
    result: list[tuple[int, bool]] = [(1, False)] * len(images)
    used_i, used_j = set(), set()
    for _, i, j in sorted(pairs):
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        result[i] = (int(COUNT.match(counts[j]["text"]).group(1)), True)
    return result


MIN_PICTURE = 4.0       # pt: a thinner image box is a sliver (tile seam, rule), never a part picture


def _pictures(images: list[tuple]) -> list[tuple]:
    return [b for b in images if b[2] - b[0] >= MIN_PICTURE and b[3] - b[1] >= MIN_PICTURE]


def _continuation(page, spans: list[dict], pictures: list[tuple], pno: int, number: int, out_dir: str) -> dict:
    """One unnumbered page continuing step `number`: its substep numbers, its "Nx" count and the
    union of its pictures."""
    subs = sorted({int(s["text"]) for s in spans if NUM.match(s["text"]) and _in(s["size"], SUB)})
    reps = [int(COUNT.match(s["text"]).group(1)) for s in spans
            if COUNT.match(s["text"]) and (COUNT_MAX <= s["size"] <= SUB[1] or _in(s["size"], BIG_REPEAT))]
    box = [min(b[0] for b in pictures), min(b[1] for b in pictures),
           max(b[2] for b in pictures), max(b[3] for b in pictures)]
    crop = f"crops/p{pno}_s{number}_cont.png"
    _clip(page, box, PICTURE_DPI, os.path.join(out_dir, crop))
    out = {"page": pno, "substeps": subs, "pictureBox": box, "picture": crop}
    if reps:
        out["repeat"] = max(reps)
    return out


def _inventory(page, spans: list[dict], images: list[tuple], crops: str, out_dir: str, pno: int,
               already_have: bool = False) -> list[dict]:
    from scipy.optimize import linear_sum_assignment
    import numpy as np

    images = _pictures(images)
    counts = [s for s in spans if COUNT.match(s["text"]) and s["size"] < COUNT_MAX]
    elements = [s for s in spans if ELEMENT.match(s["text"])]
    pairs = []
    for c in counts:
        cx = _center(c["bbox"])[0]
        below = [e for e in elements if -1.0 <= e["bbox"][1] - c["bbox"][1] <= 20.0 and abs(e["bbox"][0] - c["bbox"][0]) <= 15.0]
        if below:
            e = min(below, key=lambda e: abs(e["bbox"][1] - c["bbox"][1]))
            pairs.append((c, e, cx))
    if len(pairs) < (2 if already_have else 5):
        return []
    cost = np.full((len(pairs), len(images)), 1e6, dtype=np.float64)
    for i, (c, e, cx) in enumerate(pairs):
        cb, eb = c["bbox"], e["bbox"]
        for j, ib in enumerate(images):
            dx_left = abs(ib[0] - cb[0])
            cx_in = (ib[0] - 8.0 <= cx <= ib[2] + 12.0)
            if not (dx_left <= 22.0 or cx_in):
                continue
            if ib[1] > cb[1] - 2.0 or ib[3] > eb[3] + 6.0:
                continue
            dy_gap = cb[1] - ib[3]
            if dy_gap < -16.0 or dy_gap > 36.0:
                continue
            cost[i, j] = 2.0 * dx_left + abs(max(0.0, dy_gap) - 3.0) + 1.5 * max(0.0, -dy_gap)
    row_ind, col_ind = linear_sum_assignment(cost) if (len(pairs) and len(images)) else ([], [])
    matched = {int(r): int(c_i) for r, c_i in zip(row_ind, col_ind) if cost[r, c_i] < 120.0}
    out = []
    for k, (c, e, _cx) in enumerate(pairs):
        crop = None
        if k in matched:
            b = images[matched[k]]
            crop = f"crops/inv_p{pno}_{k}_{e['text']}.png"
            _clip(page, b, CROP_DPI, os.path.join(out_dir, crop))
        out.append({"element": e["text"], "count": int(COUNT.match(c["text"]).group(1)), "crop": crop})
    return out


def extract_booklet(pdf_path: str, out_dir: str) -> dict:
    doc = pymupdf.open(pdf_path)
    with open(pdf_path, "rb") as source:
        source_hash = hashlib.file_digest(source, "sha256").hexdigest()
    crops = os.path.join(out_dir, "crops")
    os.makedirs(crops, exist_ok=True)
    texts: list[str] = []
    steps: list[dict] = []
    inventory: list[dict] = []
    pending_sections: list[int] = []
    diagnostics: list[dict] = []
    raster_pages: list[int] = []
    unparsed_pages: list[int] = []
    # Pages with pictures but no step number between two steps continue the step before (the side
    # build's later substeps, its "Nx", the page that puts it on the model). Held until the next step
    # shows up, so pages after the last step (finished model, tips) are never folded in.
    held: list[dict] = []

    for pno, page in enumerate(doc, start=1):
        texts.append(page.get_text())
        spans = _spans(page)
        page_images = page.get_image_info()
        full_page_raster = any(pymupdf.Rect(i["bbox"]).get_area() >= page.rect.get_area() * .9 for i in page_images)
        if not spans and full_page_raster:
            from .raster import raster_step
            raster_pages.append(pno)
            step, issues = raster_step(page, out_dir)
            diagnostics.extend(issues)
            if step:
                steps.append(step)
            else:
                unparsed_pages.append(pno)
            continue
        images = _images(page)
        mains = sorted(
            (s for s in spans if NUM.match(s["text"]) and _in(s["size"], MAIN)),
            key=lambda s: int(s["text"]),
        )
        pending_sections += [int(s["text"]) for s in spans if NUM.match(s["text"]) and _in(s["size"], SECTION)]
        if not mains:
            found = _inventory(page, spans, images, crops, out_dir, pno, already_have=bool(inventory))
            inventory += found
            section_page = any(NUM.match(s["text"]) and (_in(s["size"], SECTION) or s["size"] >= BAG_MIN) for s in spans)
            pics = _pictures(images)
            if steps and not found and not section_page and pics:
                held.append(_continuation(page, spans, pics, pno, steps[-1]["number"], out_dir))
            continue
        if held and steps:
            owner = steps[-1]
            for c in held:
                owner.setdefault("continuations", []).append(c)
                owner["substeps"] = sorted(set(owner["substeps"]) | set(c["substeps"]))
                if c.get("repeat"):
                    owner["repeat"] = c["repeat"]
        held = []

        counts = [s for s in spans if COUNT.match(s["text"]) and s["size"] < COUNT_MAX]
        page_steps = []
        for m in mains:
            st = {"page": pno, "number": int(m["text"]), "picture": None, "callout": [], "substeps": [], "_b": m["bbox"]}
            if pending_sections:
                st["section"] = pending_sections.pop(0)
                pending_sections.clear()
            page_steps.append(st)

        def nearest_step(point):
            return min(page_steps, key=lambda st: math.hypot(point[0] - _center(st["_b"])[0], point[1] - _center(st["_b"])[1]))

        # callout boxes: same image set seen once (fill and outline paths overlap)
        callout_images: set[int] = set()
        seen_sets: set[frozenset] = set()
        for box, fill in _boxes(page):
            inside = [i for i, b in enumerate(images) if _inside(b, box)
                      and b[2] - b[0] >= MIN_PART_SIDE and b[3] - b[1] >= MIN_PART_SIDE]
            box_counts = [c for c in counts if _inside(c["bbox"], box)]
            # a one-part callout may print no count: the pale-blue fill still marks it (several
            # pictures in a count-less pale-blue box are a tip panel, not a callout)
            if not inside or not (box_counts or (_callout_fill(fill) and len(inside) == 1)) or frozenset(inside) in seen_sets:
                continue
            seen_sets.add(frozenset(inside))
            callout_images.update(inside)
            below = [st for st in page_steps if st["_b"][1] >= box[3] - 2]
            owner = min(below or page_steps, key=lambda st: math.hypot(st["_b"][0] - box[0], st["_b"][1] - box[3]))
            ordered = sorted(inside, key=lambda i: (round(images[i][0]), images[i][1]))
            for (count, found), i in zip(_pair_counts([images[i] for i in ordered], box_counts), ordered):
                crop = f"crops/p{pno}_s{owner['number']}_c{len(owner['callout'])}.png"
                _clip(page, images[i], CROP_DPI, os.path.join(out_dir, crop))
                owner["callout"].append({"crop": crop, "count": count, "countFound": found, "box": [round(v, 2) for v in images[i]]})

        # step pictures: union of the remaining images nearest each step
        unions: dict[int, list[float]] = {}
        for i, b in enumerate(images):
            if i in callout_images:
                continue
            st = nearest_step(_center(b))
            # A bag-opening illustration sits left of the initial step in
            # section-start spreads. It is not part of the assembly image.
            if "section" in st and st["_b"][0] > page.rect.width*.4 and b[2] < st["_b"][0]:
                continue
            u = unions.setdefault(id(st), list(b))
            unions[id(st)] = [min(u[0], b[0]), min(u[1], b[1]), max(u[2], b[2]), max(u[3], b[3])]
        for st in page_steps:
            if id(st) in unions:
                st["pictureBox"] = unions[id(st)]
                st["picture"] = f"crops/p{pno}_s{st['number']}_picture.png"
                _clip(page, unions[id(st)], PICTURE_DPI, os.path.join(out_dir, st["picture"]))

        for s in spans:
            if NUM.match(s["text"]) and _in(s["size"], SUB):
                st = nearest_step(_center(s["bbox"]))
                if int(s["text"]) not in st["substeps"]:
                    st["substeps"].append(int(s["text"]))
            m = COUNT.match(s["text"])
            if m and (COUNT_MAX <= s["size"] <= SUB[1] or _in(s["size"], BIG_REPEAT)):
                nearest_step(_center(s["bbox"]))["repeat"] = int(m.group(1))
        for st in page_steps:
            st["substeps"].sort()
            del st["_b"]
        steps += page_steps

    if raster_pages:
        from .raster import recover_raster_sequence
        recover_raster_sequence(doc, steps, raster_pages, unparsed_pages, diagnostics, out_dir)
    visual = hashlib.sha256()
    for step in steps:
        for crop in [step.get("picture"), *(c["crop"] for c in step["callout"])]:
            if crop:
                with open(os.path.join(out_dir, crop), "rb") as image:
                    visual.update(image.read())
    booklet = {
        "id": os.path.splitext(os.path.basename(pdf_path))[0],
        "textHash": hashlib.sha256("".join(texts).encode("utf-8")).hexdigest(),
        "pages": doc.page_count,
        "steps": steps,
        "inventory": inventory,
        "diagnostics": diagnostics,
        "rasterPages": raster_pages,
        "unparsedPages": unparsed_pages,
        "visualHash": visual.hexdigest(),
        "sourceHash": source_hash,
    }
    for prev, current in zip(steps, steps[1:]):
        if current["number"] != prev["number"] + 1:
            diagnostics.append({"page": current["page"], "code": "step-sequence",
                                "message": f"Step {prev['number']} on page {prev['page']} followed by {current['number']}; verify missing, restarted or obscured labels."})
    if not steps:
        diagnostics.append({"code": "no-steps", "message": "No instruction steps extracted; this is not a complete extraction."})
    doc.close()
    with open(os.path.join(out_dir, "booklet.json"), "w") as f:
        json.dump(booklet, f, indent=1)
    return booklet
