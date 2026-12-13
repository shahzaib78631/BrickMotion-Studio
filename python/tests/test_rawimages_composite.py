"""A step picture stored as a flat background image with the model drawn over it in other images
(40904 pages 12, 15, 17, 20, 28): the model picture is the background with every image over it."""
import numpy as np
import pymupdf

from booklet_mpd.rawimages import main_model_image_info, step_pictures

BG = (212, 236, 252)


def _png(w, h, rgb, square=None) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    pix.set_rect(pix.irect, rgb)
    if square:
        pix.set_rect(pymupdf.IRect(*square), (150, 60, 30))
    return pix.tobytes("png")


def test_flat_background_image_takes_the_images_drawn_over_it():
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=596)
    page.insert_image(pymupdf.Rect(100, 100, 300, 260), stream=_png(400, 320, BG))
    # the model, drawn at twice the resolution inside a slightly smaller box
    page.insert_image(pymupdf.Rect(110, 110, 290, 250), stream=_png(720, 560, BG, square=(200, 150, 520, 410)))
    rgb, pts = main_model_image_info(page, pymupdf.Rect(90, 90, 310, 270))
    assert rgb is not None
    brown = np.all(np.abs(rgb.astype(int) - (150, 60, 30)) < 30, axis=2)
    assert brown.mean() > 0.15
    assert abs(pts - 0.5) < 0.05           # the background's scale is kept


def test_single_model_image_is_unchanged():
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=596)
    page.insert_image(pymupdf.Rect(100, 100, 300, 260), stream=_png(400, 320, BG, square=(100, 100, 300, 220)))
    rgb, pts = main_model_image_info(page, pymupdf.Rect(90, 90, 310, 270))
    assert rgb.shape[:2] == (320, 400)
    assert abs(pts - 0.5) < 1e-6


def test_picture_split_into_tiles_is_put_back_together():
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=596)
    # one model cut into many high-resolution tiles, the biggest holding only part of it
    page.insert_image(pymupdf.Rect(100, 100, 300, 200), stream=_png(800, 400, (150, 60, 30)))
    for k in range(20):
        page.insert_image(pymupdf.Rect(100 + 10 * k, 199, 110 + 10 * k, 260), stream=_png(40, 244, (200, 30, 30)))
    for k in range(12):
        page.insert_image(pymupdf.Rect(140 + 10 * k, 60, 150 + 10 * k, 101), stream=_png(40, 164, (30, 120, 40)))
    # a separate substep picture elsewhere in the box is not part of it
    page.insert_image(pymupdf.Rect(400, 100, 460, 160), stream=_png(240, 240, (20, 20, 200)))
    rgb, pts = main_model_image_info(page, pymupdf.Rect(50, 50, 480, 280))
    h, w = rgb.shape[:2]
    assert abs(w * pts - 200) < 3 and abs(h * pts - 200) < 3      # 100..300 x 60..260
    def share(c):
        return np.all(np.abs(rgb.astype(int) - c) < 30, axis=2).mean()
    assert share((200, 30, 30)) > 0.2 and share((30, 120, 40)) > 0.05
    assert share((20, 20, 200)) == 0


def test_complete_picture_with_pointer_line_images_touching_it_is_kept():
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=596)
    # a whole model with a clean margin; a pointer line (an image strip) and an arrow image touch it
    page.insert_image(pymupdf.Rect(100, 100, 300, 260), stream=_png(400, 320, BG, square=(80, 60, 320, 260)))
    page.insert_image(pymupdf.Rect(20, 180, 101, 183), stream=_png(162, 6, (0, 0, 0)))
    page.insert_image(pymupdf.Rect(150, 40, 200, 101), stream=_png(100, 122, BG, square=(40, 0, 60, 122)))
    rgb, pts = main_model_image_info(page, pymupdf.Rect(10, 30, 310, 270))
    assert rgb.shape[:2] == (320, 400)


def test_text_inside_a_composited_picture_leaves_no_box():
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=596)
    page.insert_image(pymupdf.Rect(100, 100, 300, 260), stream=_png(400, 320, BG))
    page.insert_image(pymupdf.Rect(110, 110, 290, 250), stream=_png(720, 560, BG, square=(200, 150, 520, 410)))
    page.insert_text((120, 140), "3", fontsize=22)
    rgb, _pts = main_model_image_info(page, pymupdf.Rect(90, 90, 310, 270))
    white = np.all(rgb > 245, axis=2)
    assert white.mean() < 0.002            # no white patch where the label was
    dark = np.all(rgb < 60, axis=2)
    assert dark[:60, :80].mean() < 0.01    # and the label itself is gone


def test_recovers_step_picture_below_incorrect_preview_box():
    doc = pymupdf.open()
    page = doc.new_page(width=450, height=430)
    page.insert_text((22, 132), "34", fontsize=26)
    page.insert_text((225, 132), "35", fontsize=26)
    page.insert_image(pymupdf.Rect(30, 32, 100, 96), stream=_png(140, 128, BG))
    page.insert_image(pymupdf.Rect(47, 185, 170, 256), stream=_png(246, 142, (24, 20, 16)))
    page.insert_image(pymupdf.Rect(242, 170, 405, 285), stream=_png(326, 230, (180, 18, 20)))
    rgb, pts, _ = step_pictures(doc, {"page": 1, "number": 34, "pictureBox": [30, 32, 100, 96]})
    assert rgb.shape == (142, 246, 3)
    assert np.all(rgb == (24, 20, 16))
    assert pts == 0.5


def test_reads_open_mini_steps_and_final_attachment_from_continuations():
    doc = pymupdf.open()
    for text, colour in [("1", (20, 20, 20)), ("2", (12, 12, 140)), ("", (25, 25, 48))]:
        page = doc.new_page(width=450, height=400)
        if text:
            page.insert_text((40, 100), text, fontsize=22)
        page.insert_image(pymupdf.Rect(71, 115, 210, 206), stream=_png(278, 182, colour))
    box = [71, 115, 210, 206]
    step = {"page": 1, "number": 12, "pictureBox": box, "substeps": [1, 2], "repeat": 2,
            "continuations": [{"page": 2, "pictureBox": box, "substeps": [2]},
                              {"page": 3, "pictureBox": box, "substeps": []}]}
    rgb, pts, subs = step_pictures(doc, step)
    assert np.all(rgb == (25, 25, 48)) and pts == 0.5
    assert len(subs) == 1 and subs[0]["open"] and subs[0]["count"] == 2
    assert [stage["step"] for stage in subs[0]["stages"]] == [1, 2]
    first, second = subs[0]["stages"]
    assert np.any(first["rgb"][:, :, 2] == 20)
    assert np.any(second["rgb"][:, :, 2] == 140)
