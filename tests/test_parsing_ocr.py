from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def test_visible_invoice_with_broken_unicode_mapping_falls_back_to_ocr(tmp_path):
    from pathlib import Path

    import reportlab
    from ledgerlens.parsing import iter_pages
    from reportlab.pdfbase import pdfmetrics, ttfonts

    path = tmp_path / "legacy-font.pdf"
    font = ttfonts.TTFont("ParserTestVera", str(Path(reportlab.__file__).parent / "fonts/Vera.ttf"))
    pdfmetrics.registerFont(font)
    buf = BytesIO()
    canvas = Canvas(buf, pagesize=(400, 200), pageCompression=0)
    canvas.setFont("ParserTestVera", 26)
    canvas.drawString(30, 90, "TOTAL DUE 987.65")
    canvas.save()
    # Same visible glyphs, but a broken ToUnicode table as seen on older bills.
    data = buf.getvalue()
    for char in set(b"TOTAL"):
        data = data.replace(f"<{char:02X}> <{char:04X}>".encode(), f"<{char:02X}> <0003>".encode())
    path.write_bytes(data)
    (page,) = iter_pages(path, "pdf")
    assert page["method"] == "ocr" and "TOTAL DUE 987.65" in page["text"]


def _scan(canvas, text):
    with Image.new("RGB", (1100, 500), "white") as image:
        ImageDraw.Draw(image).text((50, 100), text, fill="black", font=ImageFont.load_default(size=52))
        canvas.drawImage(ImageReader(image), 0, 0, width=550, height=250)


def test_hybrid_keeps_reliable_native_footer_verbatim_when_ocr_reads_scan(tmp_path):
    from ledgerlens.parsing import iter_pages

    path = tmp_path / "hybrid.pdf"
    canvas = Canvas(str(path), pagesize=(550, 250))
    _scan(canvas, "TOTAL DUE 85.76")
    # Small but selectable account identifier. Don't replace it with OCR guesses.
    footer = "Reference: Il10-l0I1 / V-0043"
    canvas.setFont("Helvetica", 3)
    canvas.drawString(12, 14, footer)
    canvas.save()
    (page,) = iter_pages(path, "pdf")
    assert page["method"] == "ocr" and "85.76" in page["text"]
    assert footer in page["text"].splitlines()


def test_hybrid_page_handles_image_scaled_by_a_form(tmp_path):
    from ledgerlens.parsing import iter_pages

    path = tmp_path / "scaled.pdf"
    c = Canvas(str(path), pagesize=(550, 250))
    c.beginForm("art")
    with Image.new("L", (1100, 500), 255) as im:
        ImageDraw.Draw(im).text((40, 60), "CHARGE 79.65", font=ImageFont.load_default(size=56), fill=0)
        c.drawImage(ImageReader(im), 0, 0, width=55, height=25)
    c.endForm()
    c.saveState()
    c.scale(10, 10)
    c.doForm("art")
    c.restoreState()
    c.drawString(15, 10, "Page 1")
    c.save()
    (page,) = iter_pages(path, "pdf")
    assert page["method"] == "ocr" and "79.65" in page["text"]


def test_scanned_and_hybrid_pdf_reads_pixels_even_with_a_native_footer(tmp_path, monkeypatch):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / "mixed.pdf"
    canvas = Canvas(str(path), pagesize=(550, 250))
    _scan(canvas, "TOTAL DUE 184.50")
    canvas.showPage()
    _scan(canvas, "INVOICE 9724")
    canvas.drawString(15, 10, "Page 2")
    canvas.showPage()
    canvas.drawString(20, 150, "Third sheet: native source")
    canvas.showPage()
    canvas.save()
    pages = list(iter_pages(path, "pdf"))
    assert [p["method"] for p in pages] == ["ocr", "ocr", "native"]
    assert "184.50" in pages[0]["text"] and "9724" in pages[1]["text"]
    # No binary available: recovery and visual previews must NOT rerun OCR.
    monkeypatch.setenv("PATH", str(tmp_path))
    assert list(iter_pages(path, "pdf", start_number=3)) == pages[2:]
    assert list(iter_pages(path, "pdf", start_number=4)) == []
    with Image.open(BytesIO(render_preview(path, "pdf", 1))) as image:
        assert image.format == "PNG" and image.getextrema()[0][0] == 0
