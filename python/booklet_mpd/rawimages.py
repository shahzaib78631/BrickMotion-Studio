"""Read a step's main-model render straight from the booklet PDF.

LEGO booklets are InDesign/Switch layouts in which every 3D render (the main model, each
sub-assembly, each callout part, even the connector line) is its own embedded raster image.
Reading the image object gives the model at native resolution without panels, connectors or
page-region render artefacts.
"""
from __future__ import annotations

import numpy as np
import pymupdf


def is_rotate_icon_rect(page, rect: pymupdf.Rect, spans: list[dict] | None = None) -> bool:
    """True when `rect` is a ~20..52pt near-square white LEGO rotate/flip icon box (never a sub-build panel)."""
    w, h = rect.width, rect.height
    if not (18.0 <= w <= 54.0 and 18.0 <= h <= 54.0 and 0.84 <= w / max(h, 1e-3) <= 1.19):
        return False
    if spans is not None:
        for s in spans:
            t = s["text"].strip()
            if not t:
                continue
            sr = pymupdf.Rect(s["bbox"])
            if rect.contains(_centre(sr)) and (t.isdigit() or (t.endswith("x") and t[:-1].isdigit())):
                return False
    return True


def step_rotate_icons(page, box: pymupdf.Rect | None = None) -> list[tuple[float, float, float, float]]:
    """Detect LEGO model-turn / flip icons inside `box` (or on `page`), returning `(x0, y0, x1, y1)` rects.

    Covers both pre-2020 cyan vector arrow icons (`rgb ~ (0, 0.62, 0.89)`) and 2020+ white square
    rounded boxes (`20..52pt`, `fill=(1,1,1)`) containing vector/raster turn symbols.
    """
    drawings = page.get_drawings()
    spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"] if s["text"].strip()]
    found: list[pymupdf.Rect] = []

    # 1. White near-square icon boxes (~24..50pt) on step pages
    for d in drawings:
        fl = d.get("fill")
        if not fl or len(fl) < 3 or min(fl[:3]) < 0.96:
            continue
        r = pymupdf.Rect(d["rect"])
        if not is_rotate_icon_rect(page, r, spans):
            continue
        if box is not None and not box.irect.intersects(pymupdf.Rect(r.x0 - 30, r.y0 - 30, r.x1 + 30, r.y1 + 30).irect):
            continue
        # Must carry border/arrow vector strokes or an icon image inside `r`
        exp = pymupdf.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2)
        has_inner = any(
            pymupdf.Rect(d2["rect"]) != r and exp.contains(pymupdf.Rect(d2["rect"])) and len(d2.get("items", [])) >= 2
            for d2 in drawings
        ) or any(
            exp.contains(pymupdf.Rect(i["bbox"])) and pymupdf.Rect(i["bbox"]).width >= 8
            for i in page.get_image_info()
        )
        if has_inner and not any(abs(r.x0 - o.x0) < 4 and abs(r.y0 - o.y0) < 4 for o in found):
            found.append(r)

    # 2. Standalone cyan-blue vector rotate arrows without a white box
    cyan: list[pymupdf.Rect] = []
    for d in drawings:
        r = pymupdf.Rect(d["rect"])
        if r.width < 3 or r.height < 3 or r.width > 60 or r.height > 60:
            continue
        for col in (d.get("fill"), d.get("color")):
            if col and len(col) >= 3 and col[0] < 0.20 and 0.45 <= col[1] <= 0.80 and col[2] > 0.72:
                cyan.append(r)
                break
    for r in cyan:
        merged = False
        for i, c in enumerate(found):
            if pymupdf.Rect(c.x0 - 20, c.y0 - 20, c.x1 + 20, c.y1 + 20).intersects(r):
                found[i] = c | r
                merged = True
                break
        if not merged and (box is None or box.irect.intersects(pymupdf.Rect(r.x0 - 25, r.y0 - 25, r.x1 + 25, r.y1 + 25).irect)):
            found.append(r)

    return [(round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1))
            for r in found if r.width >= 12.0 and r.height >= 12.0]


def pdf_inventory_items(doc, crop_dpi: int = 300) -> list[dict]:
    """Extract clean 1-to-1 `(element, count, rgb)` inventory items directly from `doc`'s parts-list pages.

    Uses Hungarian 1-to-1 assignment over all embedded raster images (`DeviceGray`, `DeviceRGB`, `DeviceCMYK`),
    preventing wide diagonal plates whose bbox overlaps `"Nx"` from stealing the upper row's picture.
    """
    import cv2
    from scipy.optimize import linear_sum_assignment
    from instructions_pdf.extract import COUNT, COUNT_MAX, ELEMENT, MAIN, _center, _in, _spans

    out: list[dict] = []
    for _pno, page in enumerate(doc, 1):
        spans = _spans(page)
        if any(s["text"].isdigit() and _in(s["size"], MAIN) for s in spans):
            continue
        counts = [s for s in spans if COUNT.match(s["text"]) and s["size"] < COUNT_MAX]
        elements = [s for s in spans if ELEMENT.match(s["text"])]
        prs = []
        for c in counts:
            below = [e for e in elements if -1.0 <= e["bbox"][1] - c["bbox"][1] <= 20.0 and abs(e["bbox"][0] - c["bbox"][0]) <= 15.0]
            if below:
                prs.append((c, min(below, key=lambda e: abs(e["bbox"][1] - c["bbox"][1]))))
        if len(prs) < (2 if out else 5):
            continue
        area = page.rect.get_area()
        imgs, seen_box = [], set()
        for info in page.get_image_info(xrefs=True):
            if not info.get("xref") or info.get("bpc", 8) < 8:
                continue
            b = tuple(info["bbox"])
            w, h = b[2] - b[0], b[3] - b[1]
            if w < 4.0 or h < 4.0 or w * h > 0.35 * area:
                continue
            kb = tuple(round(v, 1) for v in b)
            if kb not in seen_box:
                seen_box.add(kb)
                imgs.append((b, int(info["xref"])))
        cost = np.full((len(prs), len(imgs)), 1e6, dtype=np.float64)
        for i, (c, e) in enumerate(prs):
            cb, eb = c["bbox"], e["bbox"]
            for j, (ib, _xref) in enumerate(imgs):
                dx_left = abs(ib[0] - cb[0])
                cx_in = (ib[0] - 8.0 <= _center(cb)[0] <= ib[2] + 12.0)
                if not (dx_left <= 22.0 or cx_in):
                    continue
                if ib[1] > cb[1] - 2.0 or ib[3] > eb[3] + 6.0:
                    continue
                dy_gap = cb[1] - ib[3]
                if dy_gap < -16.0 or dy_gap > 36.0:
                    continue
                cost[i, j] = 2.0 * dx_left + abs(max(0.0, dy_gap) - 3.0) + 1.5 * max(0.0, -dy_gap)
        row_ind, col_ind = linear_sum_assignment(cost) if (len(prs) and len(imgs)) else ([], [])
        matched = {int(r): int(c_i) for r, c_i in zip(row_ind, col_ind) if cost[r, c_i] < 120.0}
        for i, (c, e) in enumerate(prs):
            rgb_img = None
            if i in matched:
                ib, xref = imgs[matched[i]]
                raw = _rgb_image(page, xref)
                tw = max(1, round((ib[2] - ib[0]) * crop_dpi / 72.0))
                th = max(1, round((ib[3] - ib[1]) * crop_dpi / 72.0))
                if raw.shape[1] != tw or raw.shape[0] != th:
                    raw = cv2.resize(raw, (tw, th), interpolation=cv2.INTER_AREA if tw < raw.shape[1] else cv2.INTER_LINEAR)
                rgb_img = raw
            out.append({"element": e["text"], "count": int(COUNT.match(c["text"]).group(1)), "rgb": rgb_img})
    return out


def _panels(page) -> list[pymupdf.Rect]:
    area = page.rect.get_area()
    found = []
    for drawing in page.get_drawings():
        rect = pymupdf.Rect(drawing["rect"])
        if drawing.get("fill") and 0.015 * area <= rect.get_area() <= 0.6 * area:
            if is_rotate_icon_rect(page, rect):
                continue
            found.append(rect)
    return found


def main_model_image_info(page, box: pymupdf.Rect | None = None, *,
                          require_drawing: bool = False) -> tuple[np.ndarray | None, float | None]:
    """The model picture outside every filled panel (optionally centred inside `box`) and its scale on
    the page in points per image pixel (None, None when there is no model image).

    Usually one image: the largest. Some booklets (40904) draw the picture as a flat backdrop image with
    the model over it in other images, or cut it into many tiles; then the largest image is a blank
    backdrop or one piece. So the images overlapping the largest one (and those overlapping them) are
    taken together and composited in drawing order when they cover clearly more than it, or when it is
    flat. The scale is the largest image's."""
    panels = _panels(page)
    kept = []
    for info in page.get_image_info(xrefs=True):
        if not info.get("xref") or info.get("bpc", 8) < 8:
            continue
        rect = pymupdf.Rect(info["bbox"])
        centre = pymupdf.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
        if box is not None and not box.contains(centre):
            continue
        if any(panel.contains(centre) for panel in panels):
            continue
        kept.append(info)
    if not kept:
        return None, None
    for best in sorted(kept, key=lambda i: pymupdf.Rect(i["bbox"]).get_area(), reverse=True):
        bounds = pymupdf.Rect(best["bbox"])
        if require_drawing and min(bounds.width, bounds.height) < 15:
            continue
        image = _rgb_image(page, int(best["xref"]))
        pts = (best["bbox"][2] - best["bbox"][0]) / image.shape[1]
        cluster = _cluster(kept, best)
        ux0 = min(i["bbox"][0] for i in cluster); uy0 = min(i["bbox"][1] for i in cluster)
        ux1 = max(i["bbox"][2] for i in cluster); uy1 = max(i["bbox"][3] for i in cluster)
        grown = (ux1 - ux0) * (uy1 - uy0) > TILE_GROWTH * pymupdf.Rect(best["bbox"]).get_area()
        if len(cluster) > 1 and (_flat(image) or (grown and len(cluster) >= TILED_MIN and _cut(image))):
            image = _composite(page, (ux0, uy0, ux1, uy1), pts)
        if not require_drawing or np.count_nonzero(image.max(axis=2) < 100) >= max(8, image.shape[0] * image.shape[1] * 0.003):
            return image, pts
    return None, None


FLAT_STD = 2.0       # an image this even (per channel) is a backdrop, not a picture
TILE_GROWTH = 1.15   # the overlapping images cover this much more than the largest: it is one tile of the picture
TILED_MIN = 30      # a picture cut into tiles comes as dozens of images (40904: 100-165); a whole picture
                    # touched by its arrows and pointer lines is a handful (40353: 10-13)
TOUCH = 0.5          # pt: tiles this close count as overlapping (seams)


def _flat(image: np.ndarray) -> bool:
    return bool(image.reshape(-1, 3).std(0).max() < FLAT_STD)


CUT_SHARE = 0.03     # share of an image's border pixels that are drawing (not backdrop) when the picture runs past it


def _cut(image: np.ndarray) -> bool:
    """The drawing runs into the image's edge (a tile of a bigger picture), not a whole picture with a
    margin of backdrop all round (which pointer-line and arrow images may touch without being part of)."""
    border = np.concatenate([image[:2].reshape(-1, 3), image[-2:].reshape(-1, 3),
                             image[:, :2].reshape(-1, 3), image[:, -2:].reshape(-1, 3)]).astype(np.int16)
    bg = np.median(border, axis=0)
    return bool((np.abs(border - bg).max(axis=1) > 40).mean() > CUT_SHARE)


def _axis_aligned(info: dict) -> bool:
    _a, b, c, _d = info["transform"][:4]
    return abs(b) < 1e-6 and abs(c) < 1e-6


def _cluster(infos: list[dict], seed: dict) -> list[dict]:
    """`seed` and every axis-aligned image linked to it through overlapping boxes, in drawing order."""
    def touch(p, q):
        return not (p[2] < q[0] - TOUCH or q[2] < p[0] - TOUCH or p[3] < q[1] - TOUCH or q[3] < p[1] - TOUCH)
    members = {id(seed)}
    frontier = [seed]
    while frontier:
        cur = frontier.pop()
        for info in infos:
            if id(info) not in members and _axis_aligned(info) and touch(cur["bbox"], info["bbox"]):
                members.add(id(info))
                frontier.append(info)
    return [i for i in infos if id(i) in members]


def _composite(page, extent: tuple, pts: float) -> np.ndarray:
    """The page rendered over `extent` (page points) at `pts`: the images there with the PDF's own
    transparency (soft masks, transparency groups), text left out (substep numbers, counts)."""
    x0, y0, x1, y1 = extent
    clip = pymupdf.Rect(x0, y0, x1, y1)
    src = page
    if any(clip.intersects(pymupdf.Rect(sp["bbox"])) for blk in page.get_text("dict")["blocks"]
           for ln in blk.get("lines", []) for sp in ln["spans"] if sp["text"].strip()):
        one = pymupdf.open()
        one.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        src = one[0]
        for blk in src.get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                for sp in ln["spans"]:
                    if sp["text"].strip():
                        src.add_redact_annot(pymupdf.Rect(sp["bbox"]), fill=False)
        src.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    zoom = 1.0 / pts
    pix = src.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
    if pix.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()


def main_model_image(page, box: pymupdf.Rect | None = None) -> np.ndarray | None:
    return main_model_image_info(page, box)[0]


CALLOUT_FILL = (0.70, 0.84, 0.95)     # parts-list boxes (pale blue)
SUB_COUNT_MIN = 12.0                   # pt: a sub-build's "Nx" is printed large (parts-list counts are ~8 pt)
SUBSTEP = (15.5, 22.5)                 # pt: mini-step numbers inside a sub-build panel


def _rgb_image(page, xref: int) -> np.ndarray:
    pix = pymupdf.Pixmap(page.parent, xref)
    if pix.alpha or pix.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(pix, 0) if pix.alpha else pix)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()


def _centre(r: pymupdf.Rect) -> pymupdf.Point:
    return pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)


def subbuild_images(page, box: pymupdf.Rect | None = None) -> list[dict]:
    """Sub-build panels of a step: filled boxes holding a small assembly built apart and then attached
    (cream in BrickHeadz/Technic booklets, white in older ones), e.g. a headlight brick with a plate on
    its side stud, "2x". A panel may hold numbered mini-steps ("1", "2", ...); each picture shows the
    unit so far, so the last one shows it all. Boxes nested in a panel (parts lists, sub-sub-builds) and
    their text are left out of it.

    Returns [{"rgb", "pts_per_px", "count", "panel", "substeps"}] for panels whose centre is inside `box`
    (the step's picture area). Whether a panel really is a sub-build (and not cover art, a finished-model
    preview or a part shown large) is decided when it is solved: the unit has to explain the picture."""
    area = page.rect.get_area()
    fills = [(pymupdf.Rect(d["rect"]), tuple(d["fill"])) for d in page.get_drawings()
             if d.get("fill") is not None and len(d["fill"]) >= 3]
    page_fill = max(fills, key=lambda f: f[0].get_area())[1] if fills else None
    candidates: list[tuple[pymupdf.Rect, tuple]] = []
    for rect, fill in fills:
        if not (0.015 * area <= rect.get_area() <= 0.6 * area) or min(fill) < 0.15:
            continue                                  # page background, outline / shadow paths
        if all(abs(a - b) < 0.04 for a, b in zip(fill, CALLOUT_FILL)):
            continue                                  # parts list
        if fill == page_fill and rect.get_area() > 0.3 * area:
            continue
        if min(fill[:3]) > 0.96 and is_rotate_icon_rect(page, rect):
            continue                                  # white rotate/flip icon box, never a sub-build panel
        if any(abs(rect.x0 - p.x0) < 2 and abs(rect.y0 - p.y0) < 2 and abs(rect.x1 - p.x1) < 2 and abs(rect.y1 - p.y1) < 2
               for p, _f in candidates):
            continue
        candidates.append((rect, fill))
    images = [(pymupdf.Rect(i["bbox"]), i) for i in page.get_image_info(xrefs=True)
              if i.get("xref") and i.get("bpc", 8) >= 8]
    spans = [s for b in page.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"] if s["text"].strip()]
    out = []
    for panel, _fill in candidates:
        if box is not None and not box.contains(_centre(panel)):
            continue
        # boxes nested in the panel that hold pictures of their own (a parts list, a sub-sub-build); a
        # plain patch behind the "Nx" count is not one
        nested = [r for r, _f in fills if r != panel and panel.contains(r) and r.get_area() < 0.9 * panel.get_area()
                  and any(r.contains(_centre(ir)) and ir.width >= 6 and ir.height >= 6 for ir, _i in images)]
        def own(r: pymupdf.Rect) -> bool:
            c = _centre(r)
            return panel.contains(c) and not any(n.contains(c) for n in nested)
        # pictures drawn in the panel (not a large render the panel only frames part of)
        inside = [(r, i) for r, i in images if own(r) and r.width >= 6 and r.height >= 6
                  and (r & panel).get_area() >= 0.8 * r.get_area()]
        if not inside:
            continue
        if any(s["text"].strip().endswith("x") and s["text"].strip()[:-1].isdigit() and s["size"] < SUB_COUNT_MIN
               and own(pymupdf.Rect(s["bbox"])) for s in spans):
            continue                                  # a parts list (small "Nx" under each part), older layouts
        count_boxes = [pymupdf.Rect(s["bbox"]) for s in spans if s["text"].strip().endswith("x") and s["text"].strip()[:-1].isdigit()]
        # mini-step numbers (not the digits of an "Nx" count, which some layouts print as a separate span)
        numbers = [(int(s["text"].strip()), pymupdf.Rect(s["bbox"])) for s in spans
                   if s["text"].strip().isdigit() and SUBSTEP[0] <= s["size"] <= SUBSTEP[1] and own(pymupdf.Rect(s["bbox"]))
                   and not any(abs(pymupdf.Rect(s["bbox"]).x0 - c.x0) < 2 and abs(pymupdf.Rect(s["bbox"]).y0 - c.y0) < 2 for c in count_boxes)]
        stages = []
        if numbers:
            # Pair every unique mini-step number (1, 2, ..., K) 1-to-1 with its nearest substantial image
            # right-of / below the number (preserving progressive build stages inside multi-step panels!)
            by_n: dict[int, pymupdf.Rect] = {}
            for n_val, n_rect in numbers:
                by_n.setdefault(n_val, n_rect)
            big_all = max(r.get_area() for r, _i in inside)
            subst = [(idx_i, r, i) for idx_i, (r, i) in enumerate(inside) if r.get_area() >= 0.12 * big_all]
            # Greedy 1-to-1 minimum-distance pairing of (step_num, substantial_image)
            pairs_cand = []
            for n_val, nr in by_n.items():
                for idx_i, r, i in subst:
                    if r.x1 >= nr.x0 - 2 and r.y1 >= nr.y0 - 2 and r.x0 >= nr.x0 - 12:
                        d2 = (r.x0 - nr.x0) ** 2 + (r.y0 - nr.y0) ** 2
                        pairs_cand.append((d2, n_val, idx_i, r, i))
            pairs_cand.sort(key=lambda x: x[0])
            used_n, used_i = set(), set()
            matched_stages: dict[int, dict] = {}
            for _d2, n_val, idx_i, _r, img_info in pairs_cand:
                if n_val in used_n or idx_i in used_i:
                    continue
                used_n.add(n_val)
                used_i.add(idx_i)
                matched_stages[n_val] = img_info
            for n_val in sorted(matched_stages):
                st_img = matched_stages[n_val]
                st_rgb = _rgb_image(page, st_img["xref"])
                stages.append({
                    "step": n_val,
                    "rgb": st_rgb,
                    "pts_per_px": (st_img["bbox"][2] - st_img["bbox"][0]) / st_rgb.shape[1],
                })
            # each mini-step's picture lies right of / below its number: the last number's nearest large picture
            last_n, last_r = max(numbers, key=lambda x: x[0])
            if last_n in matched_stages:
                best = matched_stages[last_n]
            else:
                def after(r):
                    return r.x1 >= last_r.x0 - 2 and r.y1 >= last_r.y0 - 2
                pool = [(r, i) for r, i in inside if after(r)] or inside
                big = max(r.get_area() for r, _i in pool)
                pool = [(r, i) for r, i in pool if r.get_area() >= 0.25 * big]
                best = min(pool, key=lambda x: (x[0].x0 - last_r.x0) ** 2 + (x[0].y0 - last_r.y0) ** 2)[1]
        else:
            best = max(inside, key=lambda x: x[0].get_area())[1]
        count = 1
        counts = [(s, pymupdf.Rect(s["bbox"])) for s in spans if s["text"].strip().endswith("x")
                  and s["text"].strip()[:-1].isdigit() and s["size"] >= SUB_COUNT_MIN and own(pymupdf.Rect(s["bbox"]))]
        if counts:          # the panel's own count sits at its bottom right
            s0, _r = max(counts, key=lambda x: x[1].x1 + x[1].y1)
            count = int(s0["text"].strip()[:-1])
        rgb = _rgb_image(page, best["xref"])
        out.append({"rgb": rgb, "pts_per_px": (best["bbox"][2] - best["bbox"][0]) / rgb.shape[1], "count": count,
                    "panel": [round(v, 2) for v in panel], "substeps": len({n for n, _r in numbers}),
                    "stages": stages})
    return out


def last_continuation(step: dict) -> dict | None:
    """Return the final illustrated, unnumbered page of a step."""
    return next((page for page in reversed(step.get("continuations", ())) if page.get("pictureBox")), None)


def _remove_open_build_glow(rgb: np.ndarray) -> np.ndarray:
    """Remove edge-connected blue highlights while preserving outlined pieces."""
    import cv2

    border = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]))
    background = np.median(border, axis=0).astype(np.uint8)
    red, green, blue = rgb.astype(np.int16).transpose(2, 0, 1)
    if int(background[2]) - int(background[0]) <= 12:
        return rgb
    glow = (blue - red > 12) & (blue > 195) & (green > 150)
    _, labels = cv2.connectedComponents(glow.astype(np.uint8), connectivity=4)
    outside = np.unique(np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1])))
    out = rgb.copy()
    out[np.isin(labels, outside[outside != 0])] = background
    return out


def open_subbuild(doc, step: dict, last: dict) -> dict | None:
    """Read consecutive mini-steps drawn directly on pages before attachment.

    Filled panels and page numbers are excluded. If any stage is missing,
    retain the ordinary boxed-panel evidence instead of substituting a guess.
    """
    expected = set(step.get("substeps", ()))
    if len(expected) < 2 or expected != set(range(1, len(expected) + 1)) or last.get("substeps"):
        return None
    stages = {}
    for source in (step, *step.get("continuations", ())):
        if source["page"] >= last["page"]:
            break
        page = doc[source["page"] - 1]
        panels = _panels(page)
        markers = []
        for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
            for line in block.get("lines", ()):
                for span in line["spans"]:
                    label, bounds = span["text"].strip(), pymupdf.Rect(span["bbox"])
                    if (label.isdecimal() and int(label) in expected and SUBSTEP[0] <= span["size"] <= SUBSTEP[1]
                            and not any(panel.contains(_centre(bounds)) for panel in panels)):
                        markers.append((int(label), bounds))
        if not markers:
            continue
        images = [(pymupdf.Rect(info["bbox"]), info) for info in page.get_image_info(xrefs=True)
                  if info.get("xref") and info.get("bpc", 8) >= 8]
        images = [(rect, info) for rect, info in images if not any(panel.contains(_centre(rect)) for panel in panels)]
        for number, bounds in markers:
            if number in stages:
                return None
            right = min((r.x0 for _, r in markers if r.x0 > bounds.x0 + 5), default=page.rect.x1)
            bottom = min((r.y0 for _, r in markers if abs(r.x0 - bounds.x0) <= 5 and r.y0 > bounds.y0 + 5),
                         default=page.rect.y1)
            matched = [(r, info) for r, info in images if bounds.x0 - 1 <= r.x0 and r.x1 <= right + 12
                       and bounds.y0 - 40 <= r.y0 < bottom and r.y1 <= bottom + 12]
            if not matched:
                return None
            extent = pymupdf.Rect()
            for rect, _ in matched:
                extent |= rect
            rect, info = max(matched, key=lambda item: item[0].get_area())
            if extent.get_area() < 36 or info["width"] <= 0:
                return None
            pts = max(0.33, rect.width / info["width"])
            crop = (extent + (-6, -6, 6, 6)) & page.rect
            rgb = _remove_open_build_glow(_composite(page, tuple(crop), pts))
            stages[number] = {"step": number, "rgb": rgb, "pts_per_px": pts}
    if stages.keys() != expected:
        return None
    ordered = [stages[n] for n in sorted(expected)]
    return {
        "rgb": ordered[-1]["rgb"], "pts_per_px": ordered[-1]["pts_per_px"],
        "count": int(step.get("repeat") or 1), "panel": [0, 0, 0, 0],
        "substeps": len(ordered), "stages": ordered, "open": True,
    }


def _printed_step_area(page, number: int | None) -> pymupdf.Rect | None:
    """Limit the search to the column and row of this main step number."""
    anchors = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                label = span["text"].strip()
                if label.isdecimal() and 23 <= span["size"] <= 31:
                    anchors.append((int(label), pymupdf.Rect(span["bbox"])))
    matching = [bounds for n, bounds in anchors if n == number]
    if len(matching) != 1:
        return None
    anchor = matching[0]
    # The main callout and illustration can extend to the left of the number,
    # but crossing into the next printed column changes step ownership.
    left = max((r.x0 for _, r in anchors if r.x0 < anchor.x0 - 45), default=None)
    right = min((r.x0 for _, r in anchors if r.x0 > anchor.x0 + 45), default=None)
    x0 = page.rect.x0 if left is None else anchor.x0 - 24
    x1 = page.rect.x1 if right is None else right - 12
    y1 = min((r.y0 for _, r in anchors if abs(r.x0 - anchor.x0) <= 45 and r.y0 > anchor.y0 + 15),
             default=page.rect.y1)
    return pymupdf.Rect(x0, anchor.y0 - 18, x1, y1) & page.rect


def step_pictures(doc, step: dict, *, continuations: bool = True):
    """Read the final assembly view and the side-build evidence for one step."""
    page = doc[step["page"] - 1]
    region = _printed_step_area(page, step.get("number"))
    if not step.get("pictureBox") and region is None:
        return None, None, []
    bounds = pymupdf.Rect(step["pictureBox"]) if step.get("pictureBox") else region
    area = bounds if region is None else bounds & region
    rgb, pts = main_model_image_info(page, area, require_drawing=region is not None)
    if rgb is None and region is not None:
        rgb, pts = main_model_image_info(page, region, require_drawing=True)
    if rgb is None:
        rgb, pts = main_model_image_info(page, bounds)
    subs = subbuild_images(page, area)
    if not subs and region is not None and (step.get("substeps") or int(step.get("repeat") or 1) > 1):
        subs = subbuild_images(page, region)
    last = last_continuation(step) if continuations else None
    if last is not None:
        final, final_pts = main_model_image_info(doc[last["page"] - 1], pymupdf.Rect(last["pictureBox"]))
        if final is not None:
            rgb, pts = final, final_pts
            unit = open_subbuild(doc, step, last)
            if unit is not None:
                subs = [unit]
    return rgb, pts, subs
