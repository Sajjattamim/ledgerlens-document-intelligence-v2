"""Pinned public PDF replay and small offline checks for statement labels."""

import os
from pathlib import Path

import pytest
from ledgerlens.finance import extract_invoices

from evaluation.carriers import fetch_one, load_manifest


@pytest.mark.parametrize(
    "name,total,items", [("att-wireless-guide.pdf", "195.69", 22), ("att-wireless-sample.pdf", None, 0)]
)
def test_public_bill_pages_match_printed_payee_not_marketing_or_account_id(name, total, items):
    from ledgerlens.parsing import iter_pages

    directory = os.getenv("LEDGERLENS_TEST_CARRIER_DIR")
    if not directory:
        return pytest.skip("Set LEDGERLENS_TEST_CARRIER_DIR to the downloaded public billing examples.")

    (pin,) = (doc for doc in load_manifest()["documents"] if doc["path"] == name)
    path = fetch_one(pin, Path(directory), verify_only=True)
    pages = list(iter_pages(path, "pdf"))
    (r,) = extract_invoices(iter(pages), provider=None)
    assert r["fields"]["supplier_name"].casefold() == "AT&T Mobility".casefold()
    assert r["fields"]["total"] == total and len(r["line_items"]) == items
    assert all(
        r["fields"][k] is None for k in ("currency", "invoice_number", "invoice_date", "tax", "subtotal")
    )
    for p in r["evidence"].values():
        assert p["quote"] in pages[p["page"] - 1]["text"]
    if total:
        assert r["evidence"]["total"]["page"] == 3
    if "due_date" in pin["evidence"]:
        assert r["fields"]["due_date"] == pin["invoices"][0]["fields"]["due_date"]
        printed = pin["evidence"]["due_date"]
        fact = r["evidence"]["due_date"]
        assert fact["page"] == printed["page"] and fact["quote"] in pages[printed["page"] - 1]["text"]


@pytest.mark.parametrize(
    "line,expected",
    [
        ("Due Jul 06, 2010", "2010-07-06"),
        ("DUE: 29 February 2024", "2024-02-29"),
        ("Due Jul 06, 20XX", None),
        ("Due February 29, 2025", None),
        ("Due\nJul 06, 2010", None),
        ("Due 03/04/2025", None),
        ("Due $0.00", None),
        ("Amount due Jul 06, 2010", None),
        ("Due Jul 06, 2010 to qualify for a discount", None),
    ],
)
def test_bare_due_requires_a_complete_same_line_date_not_an_amount(line, expected):
    text = f"Total amount due: $XX.XX\n{line}\nTotal $0.00"
    (record,) = extract_invoices([{"number": 2, "text": text}], provider=None)
    assert record["fields"]["total"] is record["fields"]["invoice_date"] is None
    assert record["fields"]["due_date"] == expected
    proof = record["evidence"].get("due_date")
    assert proof == ({"page": 2, "quote": line} if expected is not None else None)


def test_bare_deadline_alone_does_not_create_an_invoice():
    page = {"number": 1, "text": "Project schedule\nDue Jul 06, 2010"}
    assert not list(extract_invoices([page], provider=None))


def test_conflicting_deadlines_do_not_replace_a_printed_zero_amount_due():
    text = "Due Jul 06, 2010\nAmount due: $0.00\nPayment due date: July 7, 2010"
    (record,) = extract_invoices([{"number": 1, "text": text}], provider=None)
    assert record["fields"]["total"] == "0.00"
    assert record["fields"]["due_date"] is None and "due_date" not in record["evidence"]
    assert any(i["code"] == "ambiguous_field" and i["field"] == "due_date" for i in record["issues"])
