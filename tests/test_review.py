from copy import deepcopy

import pytest


def invoice(fields):
    return {
        "invoice_number": "SYN-100",
        "supplier_name": "Example Ltd",
        "customer_name": "Field Finance",
        "invoice_date": "2026-01-05",
        "currency": "USD",
        "subtotal": "100.00",
        "tax": "10.00",
        "total": "110.00",
        "due_date": None,
        **fields,
    }


def test_reconciliation_preserves_values_and_only_subtracts_like_currencies():
    from ledgerlens.review import compare_fields

    lhs, rhs = invoice({}), invoice({"tax": "11.00", "total": "111.00"})
    saved = deepcopy(rhs)
    result = compare_fields(lhs, rhs)
    assert result["status"] == "mismatch"
    row = next(r for r in result["rows"] if r["field"] == "total")
    assert (row["left"], row["right"], row["delta"]) == ("110.00", "111.00", "1.00")
    assert rhs == saved
    another = compare_fields(lhs, invoice({"currency": "CAD"}))
    assert next(r for r in another["rows"] if r["field"] == "total")["delta"] is None
    assert compare_fields(lhs, invoice({"subtotal": "100.0"}))["status"] == "match"
    assert compare_fields(lhs, invoice({"total": None}))["status"] == "incomplete"


def test_manual_edit_audit_revalidation_and_versions(tmp_path):
    from ledgerlens.db import connect, documents, initialize, invoices
    from ledgerlens.review import ReviewConflict, change
    from ledgerlens.settings import Settings
    from sqlalchemy import insert

    db = connect(Settings(f"sqlite:///{tmp_path}/db", tmp_path / "blobs", tmp_path / "users"))
    initialize(db)
    d = "79356954-0716-47f0-ac5b-bb5894599283"
    i = "286f7004-d8f6-4a1e-bc01-6de9cad18062"
    f = invoice({"total": "109.00"})
    try:
        with db.begin() as c:
            c.execute(
                insert(documents).values(
                    id=d, filename="synthetic.pdf", format="pdf", sha256="a" * 64, bytes=1, status="completed"
                )
            )
            c.execute(
                insert(invoices).values(
                    id=i,
                    document_id=d,
                    original_fields=f,
                    fields=f,
                    line_items=[],
                    evidence={},
                    issues=[],
                    method="rules",
                    first_page=1,
                    last_page=1,
                )
            )
        with db.begin() as c:
            revised = change(c, i, 1, {"total": "110.00"}, "Checked original statement", "reviewer")
            assert revised["version"] == 2 and revised["fields"]["total"] == "110.00"
            assert revised["original_fields"]["total"] == "109.00"
            assert revised["history"][0]["before"] == {"total": "109.00"}
            assert revised["history"][0]["actor"] == "reviewer"
        with pytest.raises(ReviewConflict), db.begin() as c:
            change(c, i, 1, {"tax": "8.00"}, "Conflicting edit", "other")
    finally:
        db.dispose()


def test_payment_link_is_fixed_and_never_from_a_document():
    from ledgerlens.review import portal

    assert portal({"supplier_name": "AT&T Mobility"})["url"] == "https://www.att.com/acctsvcs/fastpay/"
    assert portal({"supplier_name": "Unknown", "payment_url": "https://example.com"}) is None
