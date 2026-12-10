"""Opt-in regressions on the original official bytes. Never fetch or manufacture a fixture."""

import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from ledgerlens.finance import extract_invoices
from ledgerlens.parsing import iter_pages

from evaluation.common import HERE, sha256

PINS = {d["id"]: d for d in json.loads((HERE / "public_records_manifest.json").read_text())["documents"]}


def source(key):
    root = os.environ.get("LEDGERLENS_TEST_PUBLIC_DIR")
    if root is None:
        pytest.skip("Provide the five pinned local UK disclosures to run this regression")
    pin = PINS[key]
    path = Path(root) / pin["path"]
    if not path.is_file() or path.stat().st_size != pin["bytes"] or sha256(path) != pin["sha256"]:
        pytest.fail(f"Missing or changed source: {key}")
    return iter_pages(path, path.suffix[1:])


@pytest.mark.parametrize("key", [key for key, pin in PINS.items() if not pin["labels"]])
def test_spending_disclosure_is_not_an_invoice_register(key):
    pages = list(source(key))
    assert len(pages) == PINS[key]["pages"]
    assert all(p["text"].strip() for p in pages)
    assert sum(len(p.get("rows", ())) for p in pages) == PINS[key].get("rows", 0)
    count = sum(1 for _ in extract_invoices(pages, provider=None))
    assert count == 0


@pytest.fixture(scope="module")
def packet():
    return list(source("dover-foi-invoices"))


@pytest.mark.parametrize("label", PINS["dover-foi-invoices"]["labels"], ids=lambda r: f"page-{r['page']}")
def test_money_matches_independent_labels_and_its_own_printed_page(packet, label):
    n = label["page"]
    page = packet[n - 1]
    records = list(extract_invoices([page], provider=None))
    assert len(records) == 1
    record = records[0]
    for field in ("subtotal", "tax", "total"):
        value = record["fields"][field]
        assert value is not None, f"Missing {field} on page {n}"
        assert Decimal(value) == Decimal(label[field])
        proof = record["evidence"][field]
        assert proof["page"] == n and proof["quote"] in page["text"]
        assert label[field] in proof["quote"].replace(",", "")


def test_packet_records_do_not_absorb_narrative_or_the_next_invoice_header(packet):
    records = list(extract_invoices(packet, provider=None))
    ranges = [(r["first_page"], r["last_page"]) for r in records]
    assert ranges == [(r["page"], r["page"]) for r in PINS["dover-foi-invoices"]["labels"]]
    assert all(r["fields"]["invoice_number"] is None for r in records), "Do not guess identifiers"
    assert all(r["fields"]["customer_name"] is None for r in records), "A customer copy/no. is not a name"
    for record in records:
        for proof in record["evidence"].values():
            assert proof["page"] == record["first_page"]
            assert proof["quote"] in packet[proof["page"] - 1]["text"]


# Small, non-identifying, verbatim source spans also run without access to the external corpus.
# These are unit regressions, never a substitute for processing the five hash-pinned originals.
def test_woodbridge_printed_grid_heading_is_not_a_record():
    text = "Invoice Number Cost Centre Description Cost"
    assert not list(extract_invoices([{"number": 1, "text": text}], provider=None))


def test_dover_vat_rate_row_alone_is_not_invoice_level_evidence():
    text = "VAT % Net amount Total VAT Total\n20% NA 1,667.70 333.54 2,001.24"
    assert not list(extract_invoices([{"number": 9, "text": text}], provider=None))


def test_dover_empty_form_labels_do_not_make_an_invoice_by_themselves():
    text = "INVOICE\n\ninvoice date:\npayment due date:"
    count = sum(1 for _ in extract_invoices([{"number": 10, "text": text}], provider=None))
    assert count == 0
