"""Steps that run on over unnumbered pages (40904 style): the side build's later substeps, its large
"Nx" count and the page that attaches it are printed on pages without a step number."""
import pymupdf

from instructions_pdf.extract import extract_booklet


def _png(rgb=(150, 60, 30)) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pix.set_rect(pix.irect, rgb)
    return pix.tobytes("png")


def _booklet(path):
    doc = pymupdf.open()
    img = _png()
    # page 1: step 7, substep 1
    p = doc.new_page(width=842, height=596)
    p.insert_text((40, 120), "7", fontsize=26)
    p.insert_text((300, 200), "1", fontsize=22)
    p.insert_image(pymupdf.Rect(340, 180, 420, 300), stream=img)
    # page 2: no step number; substeps 2 and 3, the sub-build count printed large
    p = doc.new_page(width=842, height=596)
    p.insert_text((100, 200), "2", fontsize=22)
    p.insert_image(pymupdf.Rect(140, 180, 220, 300), stream=img)
    p.insert_text((400, 200), "3", fontsize=22)
    p.insert_image(pymupdf.Rect(440, 150, 540, 330), stream=img)
    p.insert_text((700, 540), "4x", fontsize=40)
    # page 3: no step number, no substeps: the unit going onto the model
    p = doc.new_page(width=842, height=596)
    p.insert_image(pymupdf.Rect(250, 100, 600, 450), stream=img)
    # page 4: step 8
    p = doc.new_page(width=842, height=596)
    p.insert_text((40, 120), "8", fontsize=26)
    p.insert_image(pymupdf.Rect(300, 150, 500, 400), stream=img)
    # page 5: after the last step (finished model / tips): not a continuation
    p = doc.new_page(width=842, height=596)
    p.insert_text((100, 200), "1", fontsize=22)
    p.insert_image(pymupdf.Rect(140, 180, 220, 300), stream=img)
    doc.save(path)


def test_unnumbered_pages_continue_the_step_before(tmp_path):
    path = tmp_path / "cont.pdf"
    _booklet(path)
    b = extract_booklet(str(path), str(tmp_path / "out"))
    s7, s8 = b["steps"]
    assert [s7["number"], s8["number"]] == [7, 8]
    assert s7["substeps"] == [1, 2, 3]
    assert s7["repeat"] == 4
    assert [c["page"] for c in s7["continuations"]] == [2, 3]
    assert s7["continuations"][0]["substeps"] == [2, 3]
    assert s7["continuations"][1]["substeps"] == []
    assert all(len(c["pictureBox"]) == 4 for c in s7["continuations"])
    # nothing after the last step is folded into it
    assert s8.get("continuations", []) == []
    assert s8["substeps"] == []


def test_step_page_count_up_to_big_print(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page(width=842, height=596)
    p.insert_text((40, 120), "9", fontsize=26)
    p.insert_image(pymupdf.Rect(300, 150, 500, 400), stream=_png())
    p.insert_text((700, 540), "3x", fontsize=40)
    doc.save(tmp_path / "big.pdf")
    b = extract_booklet(str(tmp_path / "big.pdf"), str(tmp_path / "out"))
    assert b["steps"][0]["repeat"] == 3


def test_bag_page_between_steps_is_not_a_continuation(tmp_path):
    """40812 prints "open bag 2" on a page of its own between two steps, its number in 47 pt."""
    doc = pymupdf.open()
    p = doc.new_page(width=842, height=596)
    p.insert_text((40, 120), "16", fontsize=26)
    p.insert_image(pymupdf.Rect(300, 150, 500, 400), stream=_png())
    p = doc.new_page(width=842, height=596)
    p.insert_text((400, 300), "2", fontsize=47)
    p.insert_image(pymupdf.Rect(300, 150, 500, 400), stream=_png())
    p = doc.new_page(width=842, height=596)
    p.insert_text((40, 120), "17", fontsize=26)
    p.insert_image(pymupdf.Rect(300, 150, 500, 400), stream=_png())
    doc.save(tmp_path / "bag.pdf")
    b = extract_booklet(str(tmp_path / "bag.pdf"), str(tmp_path / "out"))
    assert [s["number"] for s in b["steps"]] == [16, 17]
    assert "continuations" not in b["steps"][0]
