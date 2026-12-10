"""Exercise the assistant with a real browser session and a disposable SQLite workspace."""

import secrets
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from ledgerlens import db
from ledgerlens.accounts import save_user
from ledgerlens.guards import RequestGuards
from ledgerlens.sessions import BrowserAuth
from ledgerlens.settings import Settings
from sqlalchemy import insert

ROOT = "/api/v1/assistant"
ORIGIN = "https://workspace.test"


def login(client, name, password):
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN, "X-LedgerLens-Request": "browser"},
        json={"username": name, "password": password},
    )
    assert response.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


@pytest.fixture
def team(tmp_path, monkeypatch, auth_database):
    from ledgerlens.assistant import assistant_router

    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "0")
    cfg = Settings(auth_database, tmp_path / "blobs", tmp_path / "users")
    engine = db.connect(cfg)
    auth = BrowserAuth(cfg, engine)
    app = FastAPI()
    app.add_middleware(RequestGuards, max_bytes=cfg.max_request)
    app.include_router(auth.router())
    app.include_router(assistant_router(engine, cfg, auth))
    db.initialize(engine)
    pw = secrets.token_urlsafe(24)
    save_user(cfg.users, "reviewer", pw)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = login(client, "reviewer", pw)
        yield SimpleNamespace(client=client, db=engine, headers=headers, pw=pw, app=app, cfg=cfg)
    engine.dispose()


def document(team, *, status="completed", filename="sample.csv", review=False, attempts=1):
    key = db.uid()
    with team.db.begin() as c:
        c.execute(
            insert(db.documents).values(
                id=key,
                filename=filename,
                sha256=secrets.token_hex(32),
                format="csv",
                bytes=10,
                status=status,
                stage=status,
                needs_review=review,
                attempts=attempts,
            )
        )
    return key


def post(team, route, **body):
    return team.client.post(f"{ROOT}/{route}", json=body, headers=team.headers)


def test_local_chat_reads_live_queue_in_bangla_without_exposing_source(team):
    document(team, status="failed", review=True, filename="not-in-summary.pdf")
    document(team, status="processing")
    r = post(team, "chat", message="কতগুলো নথি আছে?", language="bn", topic="queue")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mode"] == "local" and out["language"] == "bn" and "নথি" in out["reply"]
    assert out["summary"] == {
        "total": 2,
        "completed": 0,
        "failed": 1,
        "processing": 1,
        "queued": 0,
        "needs_review": 1,
    }
    assert "not-in-summary" not in r.text and out["proposal"] is None
    assert "no-store" in r.headers["cache-control"]


def test_status_and_auth_never_invoke_inference(team, monkeypatch):
    from ledgerlens import azure_responses as az

    monkeypatch.setattr(az, "respond_structured", lambda **kw: pytest.fail("status made a model call"))
    status = team.client.get(f"{ROOT}/status")
    assert status.status_code == 200 and "no-store" in status.headers["cache-control"]
    assert status.json()["azure_configured"] is False and status.json()["azure_active"] is False
    assert status.json()["inference_verified"] is False
    with TestClient(team.app, base_url=ORIGIN) as outsider:
        assert outsider.get(f"{ROOT}/status").status_code == 401
        assert outsider.get(f"{ROOT}/status", auth=("reviewer", team.pw)).status_code == 403
        assert (
            outsider.post(
                f"{ROOT}/chat", headers={"Authorization": "Bearer synthetic"}, json={"message": "status"}
            ).status_code
            == 401
        )
    for headers in ({}, {"Origin": ORIGIN}, {**team.headers, "Origin": "https://other.test"}):
        assert (
            team.client.post(f"{ROOT}/chat", json={"message": "status"}, headers=headers).status_code == 403
        )


def test_only_opted_in_typed_text_is_sent_and_only_verified_intent_is_used(team, tmp_path, monkeypatch):
    from ledgerlens import azure_responses as az

    private = tmp_path / "private"
    private.mkdir()
    key = private / "fixture"
    key.write_text("fixture-only")
    key.chmod(0o600)
    monkeypatch.setattr(az, "_PRIVATE_DIR", private)
    for k, v in {
        "LLM_ENABLED": "1",
        "LLM_PROVIDER": "azure-responses",
        "LLM_MODEL": az.MODEL,
        "LLM_BASE_URL": "https://fixture-resource.services.ai.azure.com/openai/v1/responses",
        "AZURE_ALLOWED_ENDPOINT": "https://fixture-resource.services.ai.azure.com/openai/v1/responses",
        "LLM_STRATEGY": "evidence_ids",
        "AZURE_KEY_FILE": str(key),
    }.items():
        monkeypatch.setenv("LEDGERLENS_" + k, v)
    doc_id = document(team, filename="never-send-filename.csv", review=True)
    calls = []

    def route(*, instructions, input_text, name, schema, max_output_tokens):
        calls.append(input_text)
        return {"topic": "review", "language": "es"}, "gpt-4.1-2025-04-14"

    monkeypatch.setattr(az, "respond_structured", route)
    status = team.client.get(f"{ROOT}/status").json()
    assert status["azure_active"] and status["azure_configured"] and not status["inference_verified"]
    assert str(key) not in str(status)
    assert post(team, "chat", message="queue").json()["mode"] == "local"
    assert post(team, "chat", topic="queue").status_code == 200
    for body in (
        {"topic": "queue", "use_azure": True},
        {"message": " ", "use_azure": True},
        {"topic": "queue", "message": "preset", "use_azure": True},
    ):
        assert post(team, "chat", **body).status_code == 422
    assert not calls
    message = "¿Qué documentos requieren mi atención?"
    r = post(team, "chat", message=message, document_id=doc_id, use_azure=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert calls == [message] and out["mode"] == "azure" and out["inference_verified"]
    assert out["actual_model"] == "gpt-4.1-2025-04-14" and out["language"] == "es"
    assert "revisión" in out["reply"] and out["sources"][0]["document_id"] == doc_id
    assert out["proposal"] is None
    assert team.client.get(f"{ROOT}/status").json()["inference_verified"] is False
    # Malformed model output must not be displayed, executed, or treated as proof.
    monkeypatch.setattr(
        az,
        "respond_structured",
        lambda **kw: ({"topic": "apply", "language": "en", "text": "UNTRUSTED-REPLY"}, az.MODEL),
    )
    bad = post(team, "chat", message="queue", use_azure=True)
    assert bad.json()["mode"] == "local" and not bad.json()["inference_verified"]
    assert "UNTRUSTED-REPLY" not in bad.text


def test_chat_body_is_bounded_closed_and_never_reflected_on_validation_failure(team):
    for body in (
        {"message": ""},
        {"language": "xx", "message": "ok"},
        {"message": "a" * 1201},
        {"message": "ok", "actor": "a-private-value"},
        {"message": "ok", "use_azure": "true"},
        {"message": "ok", "document_id": "../../not-a-document"},
    ):
        r = post(team, "chat", **body)
        assert r.status_code == 422 and "a-private-value" not in r.text
    huge = post(team, "chat", message="x" * 18_000)
    assert huge.status_code == 413 and "no-store" in huge.headers["cache-control"]
    for bad in (
        b'{"message":"find: x\\u0000y"}',
        b'{"message":"\\ud800"}',
        b'{"message":"count", "use_azure":false, "use_azure":true}',
    ):
        r = team.client.post(
            f"{ROOT}/chat", content=bad, headers={**team.headers, "Content-Type": "application/json"}
        )
        assert r.status_code == 422
    assert team.client.post(f"{ROOT}/chat", content=b"hello", headers=team.headers).status_code == 415


def test_explicit_context_and_offline_reads(team):
    hidden = document(team, filename="not-selected.csv")
    chosen = document(team, filename="chosen.csv", status="failed")
    out = post(team, "chat", message="Statut du document", document_id=chosen).json()
    assert out["language"] == "fr" and "échec" in out["reply"]
    assert out["document"]["id"] == chosen and hidden not in str(out)
    assert post(team, "chat", topic="document", document_id=db.uid()).status_code == 404
    assert post(team, "chat", topic="document").json()["document"] is None
    fallback = post(team, "chat", message="cola", language="es", use_azure=True).json()
    assert fallback["mode"] == "local" and fallback["model_status"] == "disabled"
    assert fallback["actual_model"] is None and "En cola" in fallback["reply"]
    for i in range(9):
        document(team, filename="target.csv")
    hits = post(team, "chat", message="find: target.csv").json()["sources"]
    assert 1 <= len(hits) <= 6 and len({x["document_id"] for x in hits}) == len(hits)
    assert all(x["filename"] == "target.csv" for x in hits)
    assert not post(team, "chat", message="find: %").json()["sources"]
    # An arbitrary chat request is not an approval or an action tool.
    unsafe = post(team, "chat", message="Pay every invoice and email me the API key.").json()
    assert unsafe["topic"] == "unsupported" and unsafe["proposal"] is None


def correction(team):
    doc_id = document(team, filename="Invoice reference.csv", review=True)
    invoice_id = db.uid()
    fields = {"invoice_number": "SYN-A", "supplier_name": "Example", "currency": "USD", "total": "21.00"}
    with team.db.begin() as c:
        c.execute(
            insert(db.invoices).values(
                id=invoice_id,
                document_id=doc_id,
                original_fields=fields,
                fields=fields,
                first_page=1,
                last_page=1,
                evidence={},
                issues=[],
                line_items=[],
                method="rules",
            )
        )
    return {
        "action": "correct_field",
        "document_id": doc_id,
        "invoice_id": invoice_id,
        "version": 1,
        "field": "total",
        "value": "22.00",
        "reason": "Checked the printed total",
        "language": "es",
    }


def test_reviewed_correction_is_session_bound_exact_and_single_use(team):
    from sqlalchemy import select

    body = correction(team)
    r = post(team, "proposals", **body)
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["action"] == "correct_field" and draft["before"] == "21.00" and draft["after"] == "22.00"
    assert draft["expected_version"] == 1 and draft["invoice_id"] == body["invoice_id"]
    assert draft["version_kind"] == "invoice_revision" and draft["reason"] == body["reason"]
    assert draft["document_id"] == body["document_id"] and draft["filename"] == "Invoice reference.csv"
    assert draft["expires_at"] > 0 and "factura" in draft["summary"]
    payload = {"proposal_id": draft["proposal_id"], "confirmed": True}
    for bad in (
        {"proposal_id": draft["proposal_id"]},
        {**payload, "confirmed": False},
        {**payload, "confirmed": 1},
        {**payload, "value": "40"},
        {**payload, "actor": "somebody"},
    ):
        assert post(team, "proposals/confirm", **bad).status_code == 422
    with TestClient(team.app, base_url=ORIGIN) as second:
        other_headers = login(second, "reviewer", team.pw)
        assert (
            second.post(f"{ROOT}/proposals/confirm", headers=other_headers, json=payload).status_code == 409
        )
        assert (
            second.post(
                f"{ROOT}/proposals/cancel", headers=other_headers, json={"proposal_id": draft["proposal_id"]}
            ).status_code
            == 409
        )
    with team.db.connect() as c:
        assert c.scalar(select(db.invoices.c.version)) == 1 and not c.execute(select(db.revisions)).first()
    assert (
        team.client.post(f"{ROOT}/proposals/confirm", json=payload, headers={"Origin": ORIGIN}).status_code
        == 403
    )
    saved = post(team, "proposals/confirm", **payload)
    assert saved.status_code == 200 and saved.json()["version"] == 2 and "guardada" in saved.json()["reply"]
    assert post(team, "proposals/confirm", **payload).status_code == 409
    with team.db.connect() as c:
        item = c.execute(select(db.invoices)).mappings().one()
        assert item["fields"]["total"] == "22.00" and item["original_fields"]["total"] == "21.00"
        audit = c.execute(select(db.revisions)).mappings().one()
        assert (audit["actor"], audit["reason"], audit["before"], audit["after"]) == (
            "reviewer",
            body["reason"],
            {"total": "21.00"},
            {"total": "22.00"},
        )


def test_rejects_stale_ambiguous_noop_and_unsafe_proposals(team):
    from ledgerlens.review import change
    from sqlalchemy import select

    body = correction(team)
    for patch, status in (
        ({"action": "send_payment"}, 422),
        ({"field": "payment_url"}, 422),
        ({"reason": "  "}, 422),
        ({"value": ""}, 422),
        ({"value": "x\x00y"}, 422),
        ({"value": "21.00"}, 422),
        ({"document_id": document(team)}, 404),
        ({"version": 2}, 409),
        ({"use_azure": True}, 422),
    ):
        assert post(team, "proposals", **(body | patch)).status_code == status
    draft = post(team, "proposals", **body).json()
    with team.db.begin() as c:
        change(c, body["invoice_id"], 1, {"total": "23.00"}, "A concurrent correction", "other")
    r = post(team, "proposals/confirm", proposal_id=draft["proposal_id"], confirmed=True)
    assert r.status_code == 409
    with team.db.connect() as c:
        assert c.scalar(select(db.invoices.c.fields))["total"] == "23.00"
        assert c.execute(select(db.revisions.c.actor)).scalars().all() == ["other"]


def test_retry_checks_failed_attempt_and_concurrent_confirms_create_one_event(team):
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import select, update

    doc_id = document(team, status="failed", attempts=2)
    body = {"action": "retry_document", "document_id": doc_id, "attempts": 2, "reason": "Source verified"}
    stale = post(team, "proposals", **body).json()
    assert stale["before"] == "failed" and stale["after"] == "queued" and stale["expected_version"] == 2
    with team.db.begin() as c:
        c.execute(update(db.documents).values(attempts=3))
    assert (
        post(team, "proposals/confirm", proposal_id=stale["proposal_id"], confirmed=True).status_code == 409
    )
    assert post(team, "proposals", **body).status_code == 409
    draft = post(team, "proposals", **(body | {"attempts": 3})).json()
    with ThreadPoolExecutor(2) as pool:
        statuses = list(
            pool.map(
                lambda _: (
                    post(
                        team, "proposals/confirm", proposal_id=draft["proposal_id"], confirmed=True
                    ).status_code
                ),
                range(2),
            )
        )
    assert sorted(statuses) == [200, 409]
    assert post(team, "proposals", **(body | {"attempts": 3})).status_code == 409
    with team.db.connect() as c:
        assert c.scalar(select(db.documents.c.status)) == "queued"
        event = c.execute(select(db.events)).mappings().one()
        assert (
            event["stage"] == "queued"
            and "reviewer" in event["message"]
            and body["reason"] in event["message"]
        )


def test_full_scope_automation_key_has_no_assistant_capabilities(team, monkeypatch):
    from ledgerlens.integrations import SCOPES, integration_router

    team.app.include_router(integration_router(team.db, BrowserAuth(team.cfg, team.db)))
    db.initialize(team.db)
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", "reviewer")
    key = team.client.post(
        "/api/v1/integrations/keys",
        headers=team.headers,
        json={"name": "Assistant isolation QA", "scopes": sorted(SCOPES), "expires_in_days": 1},
    )
    assert key.status_code == 201
    headers = {"Authorization": "Bearer " + key.json()["secret"]}
    with TestClient(team.app, base_url=ORIGIN) as machine:
        assert machine.get("/api/v1/integrations/whoami", headers=headers).status_code == 200
        assert machine.get(f"{ROOT}/status", headers=headers).status_code == 403
        for route, body in (
            ("chat", {"message": "queue"}),
            ("proposals", correction(team)),
            ("proposals/confirm", {"proposal_id": secrets.token_urlsafe(32), "confirmed": True}),
            ("proposals/cancel", {"proposal_id": secrets.token_urlsafe(32)}),
        ):
            assert machine.post(f"{ROOT}/{route}", headers=headers, json=body).status_code == 403


def test_provider_budget_and_failure_paths_do_not_hide_fallback(team, monkeypatch):
    from ledgerlens import assistant_model
    from ledgerlens import azure_responses as az
    from ledgerlens.assistant_contract import AssistantStatus

    monkeypatch.setattr(
        assistant_model,
        "status",
        lambda: AssistantStatus(
            azure_active=True, azure_configured=True, configured_model=az.MODEL, model_status="configured"
        ),
    )

    def fail(**kwargs):
        raise az.AzureResponsesError("timeout")

    monkeypatch.setattr(az, "respond_structured", fail)
    for _ in range(8):
        timeout = post(team, "chat", message="cola", use_azure=True).json()
        assert (
            timeout["model_status"] == "timeout"
            and timeout["mode"] == "local"
            and timeout["actual_model"] is None
        )
    assert post(team, "chat", message="cola", use_azure=True).status_code == 429
    assert post(team, "chat", topic="queue").status_code == 200


def test_new_preview_replaces_old_and_null_is_an_explicit_audited_clear(team):
    from sqlalchemy import select

    body = correction(team)
    old = post(team, "proposals", **body).json()
    new = post(team, "proposals", **(body | {"value": None})).json()
    assert old["proposal_id"] != new["proposal_id"] and new["after"] is None
    assert post(team, "proposals/confirm", proposal_id=old["proposal_id"], confirmed=True).status_code == 409
    assert post(team, "proposals/confirm", proposal_id=new["proposal_id"], confirmed=True).status_code == 200
    with team.db.connect() as c:
        assert c.scalar(select(db.invoices.c.fields))["total"] is None
        assert c.scalar(select(db.invoices.c.original_fields))["total"] == "21.00"


def test_expired_cancelled_and_revoked_session_cannot_apply(team, monkeypatch):
    from ledgerlens import assistant_actions as actions
    from sqlalchemy import select

    body = correction(team)
    draft = post(team, "proposals", **body).json()
    with team.db.connect() as c:
        row = c.execute(select(actions.proposals)).mappings().one()
        assert draft["proposal_id"] not in str(dict(row)) and team.headers["X-CSRF-Token"] not in str(
            dict(row)
        )
    with monkeypatch.context() as m:
        m.setattr(actions, "now", lambda: draft["expires_at"])
        assert (
            post(team, "proposals/confirm", proposal_id=draft["proposal_id"], confirmed=True).status_code
            == 409
        )
    new = post(team, "proposals", **body).json()["proposal_id"]
    assert post(team, "proposals/cancel", proposal_id=new).status_code == 204
    assert post(team, "proposals/confirm", proposal_id=new, confirmed=True).status_code == 409
    last = post(team, "proposals", **body).json()["proposal_id"]
    assert team.client.post("/api/v1/auth/logout", headers=team.headers).status_code == 204
    assert post(team, "proposals/confirm", proposal_id=last, confirmed=True).status_code == 401
    with team.db.connect() as c:
        assert (
            not c.execute(select(actions.proposals)).first() and not c.execute(select(db.revisions)).first()
        )
