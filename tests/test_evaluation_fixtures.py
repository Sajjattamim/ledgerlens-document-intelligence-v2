"""Open the fixtures as documents; a matching filename suffix is not sufficient."""

import csv
import hashlib
import json
from pathlib import Path

import openpyxl
import pypdfium2 as pdfium
import xlrd
from PIL import Image
from test_evaluation_support import evaluation_path  # noqa: F401 - register module fixture

ROOT = Path(__file__).resolve().parents[1]


def test_generated_corpus_is_reproducible_and_readable(tmp_path):
    from evaluation.generate import generate

    a, b = tmp_path / "a", tmp_path / "b"
    manifest = generate(a, seed=17)
    assert manifest == generate(b, seed=17)
    assert manifest == json.loads((b / "manifest.json").read_text())
    other = {d["id"]: d for d in generate(tmp_path / "c", seed=18)["documents"]}
    docs = {d["id"]: d for d in manifest["documents"]}
    assert other["scan"]["sha256"] != docs["scan"]["sha256"]
    assert other["demo-pdf"]["sha256"] == docs["demo-pdf"]["sha256"]
    assert len(docs) == len(manifest["documents"])
    for doc in docs.values():
        data = (a / doc["path"]).read_bytes()
        assert data == (b / doc["path"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == doc["sha256"]
    valid = [d for d in docs.values() if d["cohort"] == "synthetic"]
    assert {Path(d["path"]).suffix for d in valid} == {
        ".pdf",
        ".png",
        ".jpg",
        ".tiff",
        ".xls",
        ".xlsx",
        ".csv",
    }
    for d in valid:
        for invoice in d["invoices"]:
            assert set(invoice["fields"]) == {
                "invoice_number",
                "invoice_date",
                "supplier_name",
                "customer_name",
                "subtotal",
                "tax",
                "total",
                "currency",
                "due_date",
            }
    for tag, kinds in [("native", [True]), ("scan", [False]), ("hybrid", [True, False])]:
        d = next(d for d in valid if d["layout"] == tag)
        with pdfium.PdfDocument(a / d["path"]) as pdf:
            assert [bool(page.get_textpage().get_text_bounded().strip()) for page in pdf] == kinds
    images = {Path(d["path"]).suffix: a / d["path"] for d in valid}
    for suffix, kind, frames in [(".png", "PNG", 1), (".jpg", "JPEG", 1), (".tiff", "TIFF", 2)]:
        with Image.open(images[suffix]) as image:
            assert (image.format, getattr(image, "n_frames", 1)) == (kind, frames)
            image.seek(frames - 1)
            image.load()
    xls = xlrd.open_workbook(images[".xls"])
    assert xls.nsheets >= 1 and xls.sheet_by_index(0).nrows > 1
    xlsx = openpyxl.load_workbook(images[".xlsx"], read_only=True)
    assert len(xlsx.worksheets) >= 2
    xlsx.close()
    with images[".csv"].open(newline="", encoding="utf-8-sig") as f:
        assert len(list(csv.reader(f))) > 1
    assert any(d["cohort"] == "corrupt" for d in docs.values())


def test_absent_tax_is_distinct_from_printed_zero_and_corrupt_files_are_truncated():
    root = ROOT / "evaluation" / "fixtures"
    docs = json.loads((root / "manifest.json").read_text())["documents"]
    tax_labels = [r["fields"]["tax"] for d in docs for r in d["invoices"]]
    assert None in tax_labels and "0.00" in tax_labels
    signatures = {".pdf": b"%PDF-", ".xlsx": b"PK\x03\x04", ".png": b"\x89PNG\r\n\x1a\n"}
    for d in docs:
        if d["cohort"] == "corrupt":
            path = root / d["path"]
            assert path.read_bytes().startswith(signatures[path.suffix])


def test_shipped_demo_has_visible_and_labeled_discrepancy():
    root = ROOT / "evaluation" / "fixtures"
    manifest = json.loads((root / "manifest.json").read_text())
    docs = {d["id"]: d for d in manifest["documents"]}
    pair = next(p for p in manifest["pairs"] if p["kind"] == "pdf-xlsx")
    a, b = (docs[pair[k]] for k in ("left", "right"))
    assert a["path"].startswith("demo/") and b["path"].startswith("demo/")
    left, right = [doc["invoices"][0]["fields"] for doc in (a, b)]
    assert left["invoice_number"] == right["invoice_number"]
    assert left["supplier_name"] == right["supplier_name"]
    assert (
        sorted(k for k in left if left[k] != right[k]) == sorted(pair["differing_fields"]) == ["tax", "total"]
    )
    with pdfium.PdfDocument(root / a["path"]) as pdf:
        text = pdf[0].get_textpage().get_text_bounded()
        assert "SYNTHETIC" in text and left["total"] in text
    book = openpyxl.load_workbook(root / b["path"], data_only=True)
    cells = [str(v) for sheet in book for row in sheet.values for v in row if v is not None]
    assert any("SYNTHETIC" in c for c in cells)
    assert float(right["total"]) in [float(c) for c in cells if c.replace(".", "").isdigit()]
    book.close()
