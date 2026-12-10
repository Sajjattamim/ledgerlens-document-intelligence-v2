"""Response contracts for machine keys, using the mounted app and disposable workspace."""

import re
from hashlib import sha256

import pytest
import test_integration_keys as integration
from ledgerlens.db import documents, invoices, pages, revisions
from sqlalchemy import event, insert

workspace = integration.workspace
API = "/api/v1"
PRINTED = "PAPER204"
REVIEWED = "REVIEWED705"


def callers(operation, read_scope):
    return [
        pytest.param((operation,), id="operation-only"),
        pytest.param((operation, read_scope), id="operation-plus-read"),
        "session",
        "basic",
    ]


def credentials(client, password, caller):
    if caller == "session":
        return {"headers": integration.signin(client, "staff", password)}
    if caller == "basic":
        return {"auth": ("staff", password)}
    issued, _ = integration.issue(client, password, list(caller))
    client.cookies.clear()  # A staff session must not supply the machine's read authority.
    return {"headers": {"Authorization": "Bearer " + issued["secret"]}}


def add_document(c, name, status, **progress):
    return c.execute(
        insert(documents).values(
            filename=name,
            format="pdf",
            sha256=sha256(name.encode()).hexdigest(),
            bytes=32,
            status=status,
            stage=status,
            **progress,
        )
    ).inserted_primary_key[0]


def add_page(c, doc_id, number, text):
    c.execute(
        insert(pages).values(
            document_id=doc_id, number=number, label=f"Page {number}", method="native", text=text, details={}
        )
    )


@pytest.fixture
def reviewed_invoice(workspace):
    _, _, _, engine = workspace
    with engine.begin() as c:
        doc_id = add_document(c, "sample.pdf", "completed", pages_done=1, invoice_count=1)
        add_page(c, doc_id, 1, f"Printed invoice number: {PRINTED}")
        original = {"invoice_number": PRINTED, "supplier_name": "Sample Supply", "due_date": "2026-03-15"}
        inv_id = c.execute(
            insert(invoices).values(
                document_id=doc_id,
                original_fields=original,
                fields={**original, "invoice_number": REVIEWED},
                method="rules",
                first_page=1,
                last_page=1,
                version=2,
                issues=[],
                evidence={"invoice_number": {"quote": PRINTED, "page": 1}},
                line_items=[{"description": "Sample item", "amount": "12.00"}],
            )
        ).inserted_primary_key[0]
        c.execute(
            insert(revisions).values(
                invoice_id=inv_id,
                version=2,
                before={"invoice_number": PRINTED},
                after={"invoice_number": REVIEWED},
                reason="Verified number",
                actor="sample reviewer",
            )
        )
    return doc_id, inv_id


@pytest.mark.parametrize("caller", callers("invoices:correct", "invoices:read"))
def test_correction_receipt_matches_read_authority(workspace, reviewed_invoice, caller):
    client, _, password, _ = workspace
    _, invoice_id = reviewed_invoice
    url = f"{API}/invoices/{invoice_id}"
    response = client.patch(
        url,
        **credentials(client, password, caller),
        json={
            "version": 2,
            "reason": "Checked updated terms",
            "changes": {"supplier_name": "  New Supplier  ", "invoice_number": REVIEWED, "due_date": " "},
        },
    )
    assert response.status_code == 200
    # Verify the committed revision independently of the caller's response projection.
    client.cookies.clear()
    saved = client.get(url, auth=("staff", password))
    assert saved.status_code == 200
    invoice = saved.json()
    changed = {"supplier_name": "New Supplier", "due_date": None}
    assert invoice["version"] == 3 and invoice["history"][0]["after"] == changed
    assert all(invoice["fields"][k] == v for k, v in changed.items())
    assert invoice["original_fields"]["invoice_number"] == PRINTED and len(invoice["history"]) == 2
    if caller == ("invoices:correct",):
        assert response.json() == {"id": invoice_id, "version": 3, "changes": changed}
    else:
        assert response.json() == invoice


@pytest.mark.parametrize("caller", callers("documents:reprocess", "documents:read"))
def test_legacy_retry_receipt_matches_read_authority(workspace, caller):
    client, _, password, engine = workspace
    with engine.begin() as c:
        doc_id = add_document(c, "retained.pdf", "failed", pages_done=7, attempts=2, error="Test failure")
        add_page(c, doc_id, 1, "First saved page")
        add_page(c, doc_id, 2, "Second saved page")
        other = add_document(c, "unrelated.pdf", "completed", pages_done=1)
        add_page(c, other, 1, "Unrelated page")

    url = f"{API}/documents/{doc_id}"
    response = client.post(url + "/reprocess", **credentials(client, password, caller))
    assert response.status_code == 202
    if caller == ("documents:reprocess",):
        assert response.json() == {"id": doc_id, "status": "queued"}

    client.cookies.clear()
    status = client.get(url + "/status", auth=("staff", password))
    assert status.status_code == 200
    doc = status.json()
    assert doc["id"] == doc_id and doc["filename"] == "retained.pdf"
    assert doc["status"] == doc["stage"] == "queued" and doc["error"] is None
    assert doc["pages_done"] == 2  # Count this document's durable pages, not its stale progress counter.
    if caller != ("documents:reprocess",):
        assert response.json() == doc


@pytest.mark.parametrize("mode", ["keyword", "hybrid"])
@pytest.mark.parametrize("caller", callers("search:read", "invoices:read"))
def test_search_only_queries_and_returns_permitted_content(
    workspace, reviewed_invoice, caller, mode, monkeypatch
):
    client, _, password, engine = workspace
    doc_id, _ = reviewed_invoice
    monkeypatch.setenv("LEDGERLENS_DISABLE_SEMANTIC", "1")  # Hybrid remains usable offline.
    auth = credentials(client, password, caller)
    read_invoices = False

    @event.listens_for(engine, "before_cursor_execute")
    def observe(conn, cursor, statement, params, ctx, many):
        nonlocal read_invoices
        # Check the data boundary, not just the rendered response. Never retain SQL or parameters.
        if re.search(r"\binvoices\b", statement, re.IGNORECASE):
            read_invoices = True

    def hits(q):
        response = client.get(f"{API}/search", params={"q": q, "mode": mode}, **auth)
        assert response.status_code == 200
        return response.json()["results"]

    (source,) = hits(PRINTED)
    assert (source["document_id"], source["label"], source["snippet"]) == (
        doc_id,
        "Page 1",
        f"Printed invoice number: {PRINTED}",
    )
    results = hits(REVIEWED)
    if caller == ("search:read",):
        assert not read_invoices
        assert results == []
    else:
        (field,) = results
        assert (field["document_id"], field["label"], field["snippet"]) == (
            doc_id,
            "Current invoice fields",
            f"invoice number: {REVIEWED}",
        )
        assert read_invoices
