from io import BytesIO

import pytest
from ledgerlens.parsing import ParseError, iter_pages, render_preview
from PIL import Image
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen.canvas import Canvas


@pytest.mark.parametrize(
    ("ext", "data"),
    [
        ("pdf", b"not a PDF"),
        ("pdf", b"%PDF-1.7\nno pages"),
        ("xls", b"not an OLE workbook"),
        ("xlsx", b"PK\x03\x04incomplete"),
        ("png", b"\x89PNG\r\n\x1a\n"),
        ("jpg", b"\xff\xd8\xff\xd9"),
        ("tiff", b"II*\x00"),
        ("csv", b"Account\x00Total\n"),
        ("csv", b'A,B\n"open quote'),
        ("csv", b"%PDF-1.7\nmislabeled content"),
        ("csv", b""),
        ("csv", b"\xef\xbb\xbf"),
    ],
)
def test_bad_input_has_operator_safe_parse_error(tmp_path, ext, data):
    path = tmp_path / f"private-customer-filename.{ext}"
    path.write_bytes(data)
    with pytest.raises(ParseError) as error:
        list(iter_pages(path, ext))
    assert "private-customer" not in str(error.value) and str(error.value).strip()
    if ext in ("pdf", "png", "jpg", "tiff"):
        with pytest.raises(ParseError):
            render_preview(path, ext, 1)


def test_different_real_image_format_is_not_accepted(tmp_path):
    path = tmp_path / "mislabeled.jpg"
    with Image.new("RGB", (40, 40)) as im:
        im.save(path, "PNG")
    for ext in ["jpg", "csv"]:
        with pytest.raises(ParseError):
            list(iter_pages(path, ext))


def test_decoder_format_name_is_not_an_upload_extension(tmp_path):
    path = tmp_path / "bill.png"
    with Image.new("RGB", (40, 40)) as im:
        im.save(path)
    with pytest.raises(ParseError, match="Unsupported"):
        list(iter_pages(path, "PNG"))


@pytest.mark.parametrize(("password", "can_copy"), [("private", 1), ("", 0)])
def test_protected_pdf_rejected_for_ingest_and_preview(tmp_path, password, can_copy):
    path = tmp_path / "bill.pdf"
    canvas = Canvas(
        str(path), encrypt=StandardEncryption(password, ownerPassword="owner-test", canCopy=can_copy)
    )
    canvas.drawString(50, 100, "Invoice 789")
    canvas.save()
    for op in [lambda: list(iter_pages(path, "pdf")), lambda: render_preview(path, "pdf", 1)]:
        with pytest.raises(ParseError, match="(?i)encrypt|password"):
            op()


def test_owner_encrypted_but_public_copy_permitted_pdf_is_readable(tmp_path):
    path = tmp_path / "public-guide.pdf"
    canvas = Canvas(
        str(path), encrypt=StandardEncryption("", ownerPassword="owner-test", canCopy=1, canModify=0)
    )
    canvas.drawString(30, 90, "Invoice 12345")
    canvas.save()
    (page,) = iter_pages(path, "pdf")
    assert page["text"] == "Invoice 12345"
    assert render_preview(path, "pdf", 1).startswith(b"\x89PNG")


@pytest.mark.parametrize("number", [0, -1, True, 1.25])
def test_invalid_page_number_is_not_a_source_coordinate(tmp_path, number):
    path = tmp_path / "bill.csv"
    path.write_text("x,y\n", encoding="utf-8")
    with pytest.raises(ParseError, match="(?i)page"):
        list(iter_pages(path, "csv", start_number=number))
    with pytest.raises(ParseError, match="(?i)page"):
        render_preview(path, "csv", number)


@pytest.mark.parametrize("ext", ["pdf", "png"])
def test_preview_past_last_page_is_an_error(tmp_path, ext):
    path = tmp_path / f"short.{ext}"
    if ext == "pdf":
        canvas = Canvas(str(path))
        canvas.showPage()
        canvas.save()
    else:
        with Image.new("RGB", (30, 30)) as im:
            im.save(path)
    with pytest.raises(ParseError, match="(?i)page"):
        render_preview(path, ext, 2)


def test_missing_ocr_is_actionable_and_previews_still_work(tmp_path, monkeypatch):
    path = tmp_path / "scan.png"
    with Image.new("RGB", (100, 100), "white") as im:
        im.save(path)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ParseError, match="(?i)tesseract|OCR"):
        list(iter_pages(path, "png"))
    with Image.open(BytesIO(render_preview(path, "png", 1))) as preview:
        assert preview.size == (100, 100)


@pytest.mark.parametrize("ext", ["pdf", "xlsx"])
def test_container_with_nonmatching_leading_signature_is_rejected(tmp_path, ext):
    from openpyxl import Workbook

    path = tmp_path / f"source.{ext}"
    if ext == "pdf":
        c = Canvas(str(path))
        c.drawString(20, 90, "Invoice 26")
        c.save()
    else:
        b = Workbook()
        b.active.append(["Total", 29])
        b.save(path)
        b.close()
    path.write_bytes(b"not the expected file header\n" + path.read_bytes())
    with pytest.raises(ParseError, match="(?i)signature|format"):
        list(iter_pages(path, ext))


def test_template_renamed_as_xlsx_is_not_a_plain_workbook(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "disguised.xlsx"
    b = Workbook()
    b.template = True
    b.active.append(["Template data"])
    b.save(path)
    b.close()
    with pytest.raises(ParseError, match="(?i)xlsx|format"):
        list(iter_pages(path, "xlsx"))


def test_bad_font_metadata_is_a_parse_error_not_an_internal_type_error(tmp_path):
    from zipfile import ZipFile

    from openpyxl import Workbook

    path = tmp_path / "bad-font.xlsx"
    book = Workbook()
    book.active.append(["May", 2.74])
    source = BytesIO()
    book.save(source)
    book.close()
    with ZipFile(source) as original, ZipFile(path, "w") as copy:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == "xl/styles.xml":
                data = data.replace(b'<sz val="11"', b'<sz val="large"')
            copy.writestr(item, data)
    with pytest.raises(ParseError, match="Cannot read"):
        list(iter_pages(path, "xlsx"))
