"""Counterpart discovery via the real workspace API and a disposable SQL store."""

import secrets
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.db import comparisons, documents, events, invoices, revisions
from ledgerlens.review import identity
from ledgerlens.settings import Settings
from sqlalchemy import insert, select

BASE = "/api/v1"
FIELDS = {
    "supplier_name": "Northstar Paper Ltd",
    "invoice_number": "INV-001",
    "currency": "USD",
    "invoice_date": "2025-02-04",
    "total": "1150.00",
}


@pytest.fixture
def workspace(tmp_path, auth_database):
    cfg = Settings(auth_database, tmp_path / "blobs", tmp_path / "users.json")
    password = secrets.token_urlsafe(24)
    save_user(cfg.users, "reviewer", password)
    app = create_app(cfg)
    with TestClient(app, base_url="https://ledger.test") as client:
        client.auth = ("reviewer", password)
        yield client, app.state.db


def seed(conn, doc_id, records, *, fmt="pdf", status="completed"):
    conn.execute(
        insert(documents).values(
            id=doc_id,
            filename=f"{doc_id}.{fmt}",
            format=fmt,
            sha256=sha256(doc_id.encode()).hexdigest(),
            bytes=1,
            status=status,
            invoice_count=len(records),
        )
    )
    for page, (invoice_id, overrides) in enumerate(records.items(), 1):
        fields = {**FIELDS, **overrides}
        conn.execute(
            insert(invoices).values(
                id=invoice_id,
                document_id=doc_id,
                fields=fields,
                original_fields=fields,
                identity=identity(fields),
                line_items=[],
                issues=[],
                evidence={},
                method="fixture",
                first_page=page,
                last_page=page,
            )
        )


def snapshot(db):
    with db.connect() as conn:
        return {
            t.name: conn.execute(select(t).order_by(t.c.id)).all()
            for t in (documents, invoices, events, revisions, comparisons)
        }


def discover(client, invoice_id="left", **params):
    r = client.get(f"{BASE}/invoices/{invoice_id}/counterparts", params=params)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "private, no-store"
    return r.json()


def test_counterparts_read_only_cross_document_identity_despite_discrepancy(workspace):
    client, db = workspace
    with db.begin() as conn:
        seed(conn, "statement", {"left": {}, "same-document": {}})
        seed(
            conn,
            "register",
            {
                "other": {"invoice_number": "INV-002"},
                "right": {
                    "supplier_name": "Ｎorthstar   PAPER Ltd",
                    "invoice_number": "inv-001",
                    "total": "1200",
                },
            },
            fmt="xlsx",
        )
        seed(conn, "unpublished", {"unfinished": {}}, status="processing")
    before = snapshot(db)
    result = discover(client)
    assert result["status"] == "suggested" and not result["scan_limited"] and not result["has_more"]
    (peer,) = result["candidates"]
    assert (peer["invoice_id"], peer["document_id"], peer["filename"], peer["first_page"]) == (
        "right",
        "register",
        "register.xlsx",
        2,
    )
    assert peer["total"] == "1200" and peer["supplier_name"] == "Ｎorthstar   PAPER Ltd"
    assert peer["basis"] == "identity" and set(peer["signals"]) == {
        "supplier_name",
        "invoice_number",
        "currency",
    }
    assert discover(client) == result and snapshot(db) == before


def test_counterparts_incomplete_identity_requires_corroboration_and_respects_conflicts(workspace):
    client, db = workspace
    with db.begin() as conn:
        seed(conn, "source", {"left": {}})
        seed(
            conn,
            "ledger",
            {
                # A differing total must not hide a likely counterpart.
                "date-peer": {
                    "invoice_number": None,
                    "supplier_name": "Northstar Ppaer Ltd",
                    "total": "1200",
                },
                # A Decimal amount may corroborate a name; dates need not agree.
                "amount-peer": {"invoice_number": None, "invoice_date": None, "total": "1150.0"},
                "number-conflict": {"currency": None, "invoice_number": "INV-002"},
                "currency-conflict": {"invoice_number": None, "currency": "CAD"},
                "supplier-conflict": {"currency": None, "supplier_name": "East Dock Works"},
                "only-total-date": {"invoice_number": None, "supplier_name": None},
                "unqualified-amount": {"invoice_number": None, "currency": None, "invoice_date": None},
                "unsupported": {"invoice_number": None, "total": "not a number", "invoice_date": None},
            },
            fmt="xlsx",
        )
    result = discover(client)
    assert result["status"] == "ambiguous" and not result["has_more"]
    assert [(c["invoice_id"], c["basis"], set(c["signals"])) for c in result["candidates"]] == [
        ("amount-peer", "supporting", {"supplier_name", "currency", "total"}),
        ("date-peer", "supporting", {"similar_supplier", "currency", "invoice_date"}),
    ]


def test_counterparts_limit_does_not_make_an_ambiguous_identity_unique(workspace):
    client, db = workspace
    with db.begin() as conn:
        seed(conn, "statement", {"left": {}})
        seed(conn, "loose", {"a": {"invoice_number": None}})
        seed(conn, "book", {"z": {"total": "1200"}, "b": {"total": "1180"}}, fmt="xlsx")
    result = discover(client, limit=1)
    assert result["status"] == "ambiguous" and result["has_more"] and not result["scan_limited"]
    assert [c["invoice_id"] for c in result["candidates"]] == ["b"]
    assert [c["invoice_id"] for c in discover(client)["candidates"]] == ["b", "z"]


def test_counterparts_bounded_fallback_does_not_claim_missing_or_unique(workspace, monkeypatch):
    from ledgerlens import counterparts

    monkeypatch.setattr(counterparts, "SUPPORT_SCAN", 1)
    client, db = workspace
    with db.begin() as conn:
        seed(conn, "source", {"left": {"invoice_number": None}})
        seed(conn, "book", {"a": {"supplier_name": "East Dock Works"}, "z": {}}, fmt="xlsx")
    partial = discover(client)
    assert partial["status"] == "partial" and partial["scan_limited"] and not partial["candidates"]
    with db.begin() as conn:
        seed(conn, "another", {"0": {}})
    partial = discover(client)
    assert partial["status"] == "partial" and partial["scan_limited"]
    assert [c["invoice_id"] for c in partial["candidates"]] == ["0"]


def test_counterparts_follow_corrected_identity_not_original_values(workspace):
    client, db = workspace
    with db.begin() as conn:
        seed(conn, "statement", {"left": {}})
        seed(conn, "register", {"peer": {"invoice_number": "OLD-9"}}, fmt="xlsx")
    assert discover(client)["status"] == "missing"
    correction = client.patch(
        f"{BASE}/invoices/peer",
        json={
            "version": 1,
            "changes": {"invoice_number": FIELDS["invoice_number"]},
            "reason": "Checked printed number",
        },
    )
    assert correction.status_code == 200
    prior = snapshot(db)
    (peer,) = discover(client)["candidates"]
    assert (peer["invoice_number"], peer["version"]) == (FIELDS["invoice_number"], 2)
    assert snapshot(db) == prior


def test_counterparts_private_mounted_contract_and_input_bounds(workspace, tmp_path, monkeypatch):
    from test_integration_keys import issue

    client, db = workspace
    path = f"{BASE}/invoices/left/counterparts"
    with db.begin() as conn:
        seed(conn, "source", {"left": {}})
        seed(conn, "unfinished", {"not-published": {}}, status="processing")
    for invalid in [0, 11, "no-limit"]:
        assert client.get(path, params={"limit": invalid}).status_code == 422
    for invoice in ["unknown", "not-published"]:
        assert client.get(f"{BASE}/invoices/{invoice}/counterparts").status_code == 404
    operation = client.get(f"{BASE}/openapi.json").json()["paths"][f"{BASE}/invoices/{{id}}/counterparts"]
    assert set(operation) == {"get"}
    assert operation["get"]["security"] == [{"BrowserSession": []}, {"ExplicitBasic": []}]
    assert "x-integration-scopes" not in operation["get"]
    client.auth = None
    assert client.get(path).status_code == 401
    # Issue a real read-capable machine key; a new reviewer endpoint must not
    # accidentally inherit filename access through a parameterized GET route.
    monkeypatch.setenv("LEDGERLENS_ORIGIN", "https://ledger.test")
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", "owner")
    password = secrets.token_urlsafe(24)
    save_user(tmp_path / "users.json", "owner", password)
    issued, _ = issue(client, password, ["documents:read", "invoices:read"])
    client.cookies.clear()
    denied = client.get(path, headers={"Authorization": "Bearer " + issued["secret"]})
    assert denied.status_code == 403 and "source.pdf" not in denied.text
