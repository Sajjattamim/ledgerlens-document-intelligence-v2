from io import BytesIO

from PIL import Image
from reportlab.pdfgen.canvas import Canvas


def test_native_pdf_text_and_source_specific_png_previews(tmp_path):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / "bill.pdf"
    canvas = Canvas(str(path), pagesize=(400, 200))
    for color, text in [("red", "Invoice A41"), ("blue", "Invoice B72")]:
        canvas.setFillColor(color)
        canvas.rect(0, 0, 400, 200, fill=1, stroke=0)
        canvas.setFillColor("white")
        canvas.drawString(20, 135, text)
        canvas.showPage()
    canvas.save()
    pages = list(iter_pages(path, "pdf"))
    assert [(p["number"], p["method"], p["text"].strip()) for p in pages] == [
        (1, "native", "Invoice A41"),
        (2, "native", "Invoice B72"),
    ]
    for num, expected in [(1, (255, 0, 0)), (2, (0, 0, 255))]:
        with Image.open(BytesIO(render_preview(path, "pdf", num))) as image:
            assert image.format == "PNG" and image.width > image.height
            assert image.convert("RGB").getpixel((10, 10)) == expected
        assert str(num) in pages[num - 1]["label"]


def test_nested_form_limits_cannot_hide_uninspected_images(tmp_path, monkeypatch):
    import pytest
    from ledgerlens.parsing import ParseError, iter_pages, limits, render_preview

    path = tmp_path / "forms.pdf"
    c = Canvas(str(path))
    for i in range(4):
        c.beginForm(f"box{i}")
        if i:
            c.doForm(f"box{i - 1}")
        else:
            c.drawString(22, 90, "Account summary")
        c.endForm()
    c.doForm("box3")
    c.save()
    monkeypatch.setattr(limits, "MAX_FORM_DEPTH", 2, raising=False)
    for op in [lambda: list(iter_pages(path, "pdf")), lambda: render_preview(path, "pdf", 1)]:
        with pytest.raises(ParseError, match="(?i)nesting limit"):
            op()
