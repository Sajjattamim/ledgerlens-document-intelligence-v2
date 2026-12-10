"""Machine identities and the event feed are exercised against an actual isolated SQL store."""

from datetime import UTC, datetime

import secrets
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings

ORIGIN = "https://ledger.test"
BASE = "/api/v1/integrations"


@pytest.fixture
def workspace(tmp_path, monkeypatch, auth_database):
    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", "owner")
    cfg = Settings(auth_database, tmp_path / "uploads", tmp_path / "users.json")
    key = secrets.token_urlsafe(24)
    for name in ("owner", "staff"):
        save_user(cfg.users, name, key)
    app = create_app(cfg)
    with TestClient(app, base_url=ORIGIN) as c:
        yield c, cfg, key, app.state.db


def signin(c, who, pw):
    c.cookies.clear()
    r = c.post(
        "/api/v1/auth/login",
        json={"username": who, "password": pw},
        headers={"Origin": ORIGIN, "X-LedgerLens-Request": "browser"},
    )
    assert r.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": r.json()["csrf_token"]}


def issue(c, pw, scopes):
    headers = signin(c, "owner", pw)
    r = c.post(
        BASE + "/keys",
        headers=headers,
        json={"name": "Mail intake QA", "scopes": scopes, "expires_in_days": 7},
    )
    assert r.status_code == 201, r.text[:100]
    data = r.json()
    assert {"key", "secret"} == set(data)
    return data, headers


def test_operator_issues_scoped_secret_once_and_revokes(workspace):
    c, _, pw, db = workspace
    issued, headers = issue(c, pw, ["documents:upload", "events:read"])
    from ledgerlens.integrations import keys, key_audit

    meta, secret = issued["key"], issued["secret"]
    identity = meta["id"]
    assert secret.startswith(meta["prefix"]) and len(secret) > 48
    assert meta["created_by"] == "owner" and meta["last_used_at"] is None
    assert datetime.fromisoformat(meta["expires_at"]) > datetime.now(UTC)
    listing = c.get(BASE + "/keys")
    assert listing.status_code == 200 and "no-store" in listing.headers["cache-control"]
    assert secret not in listing.text and listing.json()["keys"] == [meta]
    with db.connect() as conn:
        row = conn.execute(select(keys)).mappings().one()
        assert secret not in str(row) and "secret_hash" in row
    c.cookies.clear()
    token = {"Authorization": "Bearer " + secret}
    sample = b"invoice_number,currency,total\nSYN-900,GBP,24.00\n"
    up = c.post("/api/v1/documents", headers=token, files={"files": ("Demo.csv", sample, "text/csv")})
    assert up.status_code == 202
    doc = up.json()["documents"][0]["id"]
    assert c.get("/api/v1/documents", headers=token).status_code == 403
    assert c.get(BASE + "/keys", headers=token).status_code == 403
    assert c.get("/api/v1/session", headers=token).status_code == 403
    assert c.get("/api/v1/documents/" + doc + "/pages/1", headers=token).status_code == 403
    assert (
        c.post(
            BASE + "/keys",
            headers=token,
            json={"name": "No nesting", "scopes": ["documents:read"], "expires_in_days": 1},
        ).status_code
        == 403
    )
    feed = c.get(BASE + "/events", headers=token, params={"after": 0, "limit": 1})
    assert feed.status_code == 200
    (event,) = feed.json()["events"]
    assert event["document_id"] == doc and event["stage"] == "queued"
    assert set(event) == {"id", "document_id", "stage", "at"} and sample.decode() not in feed.text
    after = c.get(BASE + "/events", headers=token, params={"after": feed.json()["next_cursor"]}).json()
    assert after["events"] == [] and not after["has_more"]
    assert c.get(BASE + "/whoami", headers=token).json()["prefix"] == meta["prefix"]
    headers = signin(c, "owner", pw)
    lst = c.get(BASE + "/keys").json()["keys"]
    assert lst[0]["last_used_at"] is not None
    revoke = c.post(f"{BASE}/keys/{identity}/revoke", headers=headers)
    assert revoke.status_code == 200 and revoke.json()["key"]["revoked_at"]
    c.cookies.clear()
    assert c.get(BASE + "/events", headers=token).status_code == 401
    with db.connect() as conn:
        rows = conn.execute(select(key_audit)).mappings().all()
        assert {r["event"] for r in rows} >= {"created", "request", "revoked"} and secret not in str(rows)


def test_nonowner_basic_and_untrusted_clients_cannot_manage_keys(workspace):
    c, _, pw, _ = workspace
    assert c.get(BASE + "/keys").status_code == 401
    body = {"name": "crm", "scopes": ["documents:read"], "expires_in_days": 30}
    assert c.post(BASE + "/keys", auth=("owner", pw), json=body).status_code == 403
    hdr = signin(c, "staff", pw)
    listing = c.get(BASE + "/keys").json()
    assert listing["keys"] == [] and not listing["can_manage"]
    assert c.post(BASE + "/keys", headers=hdr, json=body).status_code == 403
    hdr = signin(c, "owner", pw)
    assert c.post(BASE + "/keys", json=body).status_code == 403
    assert (
        c.post(BASE + "/keys", json=body, headers={**hdr, "Origin": "https://other.example"}).status_code
        == 403
    )
    for delta in (
        {"expires_in_days": 0},
        {"expires_in_days": 91},
        {"scopes": ["admin"]},
        {"scopes": []},
        {"name": "    "},
    ):
        assert c.post(BASE + "/keys", json={**body, **delta}, headers=hdr).status_code == 422


def test_expiry_rate_limits_and_lack_of_scope_are_enforced(workspace, monkeypatch):
    c, cfg, pw, db = workspace
    from ledgerlens.integrations import keys

    issued, _ = issue(c, pw, ["documents:read"])
    c.cookies.clear()
    token = {"Authorization": "Bearer " + issued["secret"]}
    assert c.get("/api/v1/documents", headers=token).status_code == 200
    assert c.get("/api/v1/documents/absent", headers=token).status_code == 403
    assert c.get("/api/v1/documents/absent/status", headers=token).status_code == 404
    assert c.post("/api/v1/documents", headers=token, files={"files": ("a.csv", b"a,b")}).status_code == 403
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_RPM", "2")
    assert c.get("/api/v1/documents", headers=token).status_code == 429
    with db.begin() as conn:
        conn.execute(update(keys).values(expires_at=time.time() - 1))
    assert c.get("/api/v1/documents", headers=token).status_code == 401


def test_late_source_event_is_not_skipped_by_an_existing_cursor(workspace):
    from ledgerlens.db import documents, events
    from sqlalchemy import insert

    c, _, pw, db = workspace
    issued, _ = issue(c, pw, ["events:read"])
    c.cookies.clear()
    token = {"Authorization": "Bearer " + issued["secret"]}
    with db.begin() as conn:
        pk = conn.execute(
            insert(documents).values(filename="D.csv", format="csv", sha256="d" * 64, bytes=3)
        ).inserted_primary_key[0]
        conn.execute(
            insert(events).values(id=50, document_id=pk, stage="completed", message="First committed")
        )
    one = c.get(BASE + "/events", headers=token).json()
    cur = one["next_cursor"]
    assert len(one["events"]) == 1
    with db.begin() as conn:
        conn.execute(insert(events).values(id=49, document_id=pk, stage="queued", message="Committed later"))
    two = c.get(BASE + "/events", headers=token, params={"after": cur}).json()
    assert [x["stage"] for x in two["events"]] == ["queued"] and two["next_cursor"] > cur


def test_write_only_mailbox_receipt_does_not_disclose_other_document_metadata(workspace):
    c, _, pw, _ = workspace

    issued, _ = issue(c, pw, ["documents:upload"])
    c.cookies.clear()
    hdr = {"Authorization": "Bearer " + issued["secret"]}
    data = b"id,total\nFICTITIOUS-2,9\n"
    for filename, duplicate in [("operator-sensitive-name.csv", False), ("forwarded.csv", True)]:
        response = c.post("/api/v1/documents", headers=hdr, files={"files": (filename, data, "text/csv")})
        assert response.status_code == 202
        receipt = response.json()["documents"][0]
        assert set(receipt) == {"id", "status", "duplicate"} and receipt["duplicate"] is duplicate


def test_contract_describes_auth_and_required_automation_scopes(workspace):
    c, _, pw, _ = workspace
    spec = c.get("/api/v1/openapi.json", auth=("owner", pw)).json()
    schemes = spec["components"]["securitySchemes"]
    assert schemes["IntegrationBearer"] == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "LedgerLens integration key",
    }
    assert schemes["BrowserSession"]["name"] == "__Host-ledgerlens_session"
    group = spec["paths"]
    upload = group["/api/v1/documents"]["post"]
    assert {"IntegrationBearer": []} in upload["security"]
    assert upload["x-integration-scopes"] == ["documents:upload"]
    assert group[BASE + "/keys"]["post"]["security"] == [{"BrowserSession": []}]
    assert group[BASE + "/whoami"]["get"]["security"] == [{"IntegrationBearer": []}]
    assert {"IntegrationBearer": []} not in group["/api/v1/session"]["get"]["security"]
    assert "requestBody" in group["/api/v1/auth/login"]["post"]
    assert "secret" not in spec["components"]["schemas"]["KeyMetadata"]["properties"]
    assert "secret" in spec["components"]["schemas"]["IssuedKey"]["properties"]
