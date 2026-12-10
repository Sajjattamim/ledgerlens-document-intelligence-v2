from io import BytesIO

import pytest
from PIL import Image, ImageDraw, ImageFont


def test_transparent_png_is_read_against_paper_not_as_black_on_black(tmp_path):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / "alpha.png"
    with Image.new("RGBA", (1100, 300), (0, 0, 0, 0)) as im:
        ImageDraw.Draw(im).text((36, 60), "TOTAL 62.83", fill="black", font=ImageFont.load_default(size=56))
        im.save(path)
    (page,) = iter_pages(path, "png")
    assert "62.83" in page["text"]
    with Image.open(BytesIO(render_preview(path, "png", 1))) as image:
        assert image.getpixel((0, 0)) == (255, 255, 255)


def _bill(amount, size=(1100, 300)):
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).text(
        (36, 60), f"TOTAL {amount}", fill="black", font=ImageFont.load_default(size=56)
    )
    return image


def test_blank_image_has_no_fabricated_text_and_explicit_review_warning(tmp_path):
    from ledgerlens.parsing import iter_pages

    path = tmp_path / "white.png"
    with Image.new("L", (500, 250), 255) as im:
        im.save(path)
    (page,) = iter_pages(path, "png")
    assert page["method"] == "ocr" and page["text"] == ""
    assert page.get("warnings") and "OCR" in page["warnings"][0]


@pytest.mark.parametrize(("ext", "format"), [("jpeg", "JPEG"), ("jpg", "JPEG"), ("png", "PNG")])
def test_ocr_and_png_preview_use_oriented_source_pixels(tmp_path, ext, format):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / f"bill.{ext}"
    with _bill("62.80") as original, original.transpose(Image.Transpose.ROTATE_90) as stored:
        exif = Image.Exif()
        exif[274] = 6  # Portrait storage; upright document is landscape.
        exif[270] = "private test metadata"
        stored.save(path, format=format, exif=exif)
    (page,) = iter_pages(path, ext)
    assert page["number"] == 1 and page["method"] == "ocr" and "62.80" in page["text"]
    preview = render_preview(path, ext, 1)
    with Image.open(BytesIO(preview)) as image:
        assert image.format == "PNG" and image.width > image.height
        assert not image.getexif() and image.getextrema()[0][0] < 10


def test_tiff_frames_keep_own_text_preview_and_resume_number(tmp_path, monkeypatch):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / "fax.tif"
    with _bill("47.20") as first, _bill("58.60", (1600, 450)) as second:
        first.save(path, format="TIFF", save_all=True, append_images=[second], compression="tiff_deflate")
    pages = list(iter_pages(path, "tif"))
    assert [(p["number"], p["method"]) for p in pages] == [(1, "ocr"), (2, "ocr")]
    assert "47.20" in pages[0]["text"] and "58.60" in pages[1]["text"]
    assert list(iter_pages(path, "tiff", start_number=2)) == pages[1:]
    monkeypatch.setenv("PATH", str(tmp_path))
    assert list(iter_pages(path, "tiff", start_number=3)) == []
    with Image.open(BytesIO(render_preview(path, "tiff", 2))) as image:
        assert image.size == (1600, 450)
