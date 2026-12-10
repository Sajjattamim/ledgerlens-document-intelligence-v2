"""Exercise resource ceilings with ordinary small documents, not huge allocations."""

from io import BytesIO

import pytest
from ledgerlens.parsing import ParseError, iter_pages, limits, render_preview
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def test_upload_byte_limit_applies_at_the_decoder_boundary(tmp_path, monkeypatch):
    path = tmp_path / "small.csv"
    path.write_bytes(b"Month,Total\nMay,12\n")
    monkeypatch.setattr(limits, "MAX_INPUT_BYTES", 10, raising=False)
    with pytest.raises(ParseError, match="(?i)size|byte"):
        list(iter_pages(path, "csv"))


@pytest.mark.parametrize("ext", ["pdf", "tiff"])
def test_page_limit_also_applies_to_resumes_and_previews(tmp_path, ext, monkeypatch):
    path = tmp_path / f"over.{ext}"
    if ext == "pdf":
        canvas = Canvas(str(path))
        for i in range(3):
            canvas.drawString(30, 90, f"Page {i + 1}")
            canvas.showPage()
        canvas.save()
    else:
        with Image.new("1", (20, 10), 1) as a, Image.new("1", (24, 10)) as b:
            a.save(path, save_all=True, append_images=[b, a])
    monkeypatch.setattr(limits, "MAX_PAGES", 2, raising=False)
    for op in [lambda: list(iter_pages(path, ext, start_number=3)), lambda: render_preview(path, ext, 3)]:
        with pytest.raises(ParseError, match="(?i)page.*limit"):
            op()


@pytest.mark.parametrize("ext", ["pdf", "tiff", "png"])
def test_decoded_image_pixel_limit_precedes_ocr_and_preview(tmp_path, ext, monkeypatch):
    path = tmp_path / f"over.{ext}"
    with Image.new("RGB", (110, 100), "white") as big:
        if ext == "pdf":
            canvas = Canvas(str(path), pagesize=(200, 200))
            canvas.drawImage(ImageReader(big), 0, 0, 200, 200)
            canvas.save()
        elif ext == "tiff":
            with Image.new("1", (8, 8)) as small:
                small.save(path, save_all=True, append_images=[big])
        else:
            big.save(path)
    number = 2 if ext == "tiff" else 1
    monkeypatch.setattr(limits, "MAX_IMAGE_PIXELS", 10_000, raising=False)
    # No OCR is available; the size guard must fire first.
    monkeypatch.setenv("PATH", str(tmp_path))
    for op in [
        lambda: list(iter_pages(path, ext, start_number=number)),
        lambda: render_preview(path, ext, number),
    ]:
        with pytest.raises(ParseError, match="(?i)pixel"):
            op()


@pytest.mark.parametrize("ext", ["pdf", "jpg"])
def test_previews_are_downscaled_to_bounded_aspect_preserving_pngs(tmp_path, ext, monkeypatch):
    path = tmp_path / f"wide.{ext}"
    if ext == "pdf":
        canvas = Canvas(str(path), pagesize=(500, 200))
        canvas.drawString(30, 90, "Sample")
        canvas.save()
    else:
        with Image.new("L", (500, 200), 120) as im:
            im.save(path)
    monkeypatch.setattr(limits, "PREVIEW_EDGE", 180, raising=False)
    with Image.open(BytesIO(render_preview(path, ext, 1))) as im:
        assert im.format == "PNG" and im.size == (180, 72)


def test_pdf_native_renderer_cannot_round_up_past_preview_limit(tmp_path):
    path = tmp_path / "wide.pdf"
    # At this width, the renderer's ceil(width * scale) can exceed the cap by 1.
    canvas = Canvas(str(path), pagesize=(1060, 400))
    canvas.drawString(20, 80, "Wide source")
    canvas.save()
    with Image.open(BytesIO(render_preview(path, "pdf", 1))) as im:
        assert max(im.size) == limits.PREVIEW_EDGE


def test_animation_cannot_decode_prior_png_frames_before_checking_canvas(tmp_path, monkeypatch):
    path = tmp_path / "animation.png"
    with Image.new("RGB", (80, 80), "white") as first, Image.new("RGB", (80, 80), "black") as second:
        first.save(path, save_all=True, append_images=[second])
    from PIL.PngImagePlugin import PngImageFile

    monkeypatch.setattr(limits, "MAX_IMAGE_PIXELS", 30)
    # For APNG Pillow's seek to frame 2 calls load() on frame 1. This must
    # never happen before the canvas header has been checked, even on resume.
    monkeypatch.setattr(PngImageFile, "load", lambda *_: pytest.fail("Decoded before header check"))
    for op in [lambda: list(iter_pages(path, "png", start_number=2)), lambda: render_preview(path, "png", 2)]:
        with pytest.raises(ParseError, match="(?i)pixel"):
            op()


def test_native_text_limit_is_not_silent_truncation(tmp_path, monkeypatch):
    path = tmp_path / "long.pdf"
    canvas = Canvas(str(path))
    canvas.drawString(20, 90, "Invoice details exceeding a deliberately small text budget")
    canvas.save()
    monkeypatch.setattr(limits, "MAX_PAGE_CHARS", 20, raising=False)
    with pytest.raises(ParseError, match="(?i)text"):
        list(iter_pages(path, "pdf"))


def test_render_budget_limits_many_objects_before_rendering(tmp_path, monkeypatch):
    path = tmp_path / "drawing.pdf"
    canvas = Canvas(str(path))
    for i in range(5):
        canvas.rect(20 + 12 * i, 80, 10, 10, stroke=1, fill=0)
    canvas.drawString(20, 120, "Usage chart")
    canvas.save()
    monkeypatch.setattr(limits, "MAX_PAGE_OBJECTS", 4, raising=False)
    for op in [lambda: list(iter_pages(path, "pdf")), lambda: render_preview(path, "pdf", 1)]:
        with pytest.raises(ParseError, match="(?i)object.*limit"):
            op()


@pytest.mark.parametrize("ext", ["pdf", "png"])
def test_short_visual_parse_invocations_respect_output_total(tmp_path, monkeypatch, ext):
    path = tmp_path / f"one.{ext}"
    if ext == "pdf":
        canvas = Canvas(str(path))
        canvas.drawString(20, 90, "Invoice 12345")
        canvas.save()
    else:
        with Image.new("L", (660, 200), 255) as im:
            ImageDraw.Draw(im).text((10, 35), "Invoice 12345", font=ImageFont.load_default(size=56), fill=0)
            im.save(path)
    monkeypatch.setattr(limits, "MAX_TEXT_CHARS", 6)
    with pytest.raises(ParseError, match="(?i)text limit"):
        list(iter_pages(path, ext))


def test_ocr_output_length_and_execution_time_are_limited(tmp_path, monkeypatch):
    path = tmp_path / "small.png"
    with Image.new("L", (660, 200), 255) as im:
        ImageDraw.Draw(im).text((10, 35), "Invoice 12345", font=ImageFont.load_default(size=56), fill=0)
        im.save(path)
    with monkeypatch.context() as patch:
        patch.setattr(limits, "MAX_PAGE_CHARS", 4, raising=False)
        with pytest.raises(ParseError, match="(?i)text"):
            list(iter_pages(path, "png"))
    monkeypatch.setattr(limits, "OCR_TIMEOUT", 0.001, raising=False)
    with pytest.raises(ParseError, match="(?i)timed out"):
        list(iter_pages(path, "png"))


@pytest.mark.parametrize(
    "cap",
    ["MAX_COLUMNS", "MAX_CELLS", "MAX_ROWS", "MAX_CELL_CHARS", "MAX_TEXT_CHARS", "MAX_CSV_RECORD_CHARS"],
)
def test_table_limits_fail_instead_of_truncating_or_skipping_on_resume(tmp_path, monkeypatch, cap):
    path = tmp_path / "small.csv"
    path.write_text("Month,Type,Total\nMay,Data,25\nJune,Data,30\n", encoding="utf-8")
    monkeypatch.setattr(limits, cap, 2, raising=False)
    with pytest.raises(ParseError, match="(?i)limit"):
        list(iter_pages(path, "csv", start_number=2))


def test_large_table_text_is_paginated_without_losing_rows(tmp_path, monkeypatch):
    path = tmp_path / "small.csv"
    path.write_text("Month,Total\nMay,39.84\nJune,93.94\n", encoding="utf-8")
    monkeypatch.setattr(limits, "MAX_PAGE_CHARS", 11, raising=False)
    pages = list(iter_pages(path, "csv"))
    assert [p["row_start"] for p in pages] == [1, 2, 3]
    assert [p["text"] for p in pages] == ["Month\tTotal", "May\t39.84", "June\t93.94"]


@pytest.mark.parametrize(
    "cap", ["MAX_ZIP_MEMBERS", "MAX_ZIP_BYTES", "MAX_ZIP_MEMBER_BYTES", "MAX_SHEETS", "MAX_CELLS"]
)
def test_workbook_container_and_expanded_grid_limits(tmp_path, monkeypatch, cap):
    path = tmp_path / "book.xlsx"
    book = Workbook()
    book.active.append(["Summary", "Amount"])
    book.create_sheet("Usage").append(["Voice", 5])
    book.save(path)
    book.close()
    monkeypatch.setattr(limits, cap, 1, raising=False)
    with pytest.raises(ParseError, match="(?i)limit"):
        list(iter_pages(path, "xlsx"))
