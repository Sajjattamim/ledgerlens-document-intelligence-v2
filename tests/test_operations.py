"""Exercise the operations router, issuer, storage and worker in one disposable workspace."""

import os
import secrets
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from ledgerlens import db
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings
from ledgerlens.worker import run_one
from sqlalchemy import update

API = "/api/v1"
ORIGIN = "https://operations.test"
CSV = "invoice_number,supplier_name,currency,total\nTEST-1,বাংলা সরবরাহ,EUR,12.50\n".encode()


@pytest.fixture
def workspace(tmp_path, monkeypatch, auth_database):
    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    monkeypatch.setenv("LEDGERLENS_DISABLE_SEMANTIC", "1")
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "0")
    cfg = Settings(auth_database, tmp_path / "blobs", tmp_path / "accounts.json")
    auth = ("reviewer", secrets.token_urlsafe(24))
    save_user(cfg.users, *auth)
    app = create_app(cfg)

    with TestClient(app, base_url=ORIGIN) as client:
        yield client, auth, cfg, app.state.db


def upload(client, auth, name="বাংলা.csv", data=CSV):
    response = client.post(f"{API}/documents", files={"files": (name, data)}, auth=auth)
    assert response.status_code == 202, response.text
    return response.json()["documents"][0]["id"]


def test_only_one_concurrent_retry_is_queued_with_reason_and_actor(workspace):
    client, auth, cfg, engine = workspace
    doc_id = upload(client, auth, "scan.pdf", b"broken PDF")
    url = f"{API}/documents/{doc_id}"
    body = {"reason": "Retry after checking the scan"}
    assert client.post(url + "/resubmit", json=body, auth=auth).status_code == 409  # still queued
    assert run_one(cfg, engine)
    barrier = Barrier(2)

    def submit(_):
        barrier.wait(timeout=5)
        return client.post(url + "/resubmit", json=body, auth=auth)

    with ThreadPoolExecutor(2) as pool:
        replies = sorted(pool.map(submit, range(2)), key=lambda r: r.status_code)
    assert [r.status_code for r in replies] == [202, 409]
    receipt = replies[0].json()
    assert (receipt["document_id"], receipt["kind"], receipt["status"]) == (doc_id, "retry", "queued")
    history = client.get(url + "/runs", auth=auth).json()
    assert len(history["runs"]) == 1
    run = history["runs"][0]
    assert run["id"] == receipt["run_id"] and run["actor"] == auth[0] and run["reason"] == body["reason"]
    assert run_one(cfg, engine)
    run = client.get(url + "/runs", auth=auth).json()["runs"][0]
    assert run["status"] == "failed" and run["error"] and run["finished_at"]
    assert not run_one(cfg, engine)


def test_candidate_rereads_original_and_diffs_against_a_version_without_changing_it(workspace):
    client, auth, cfg, engine = workspace
    doc_id = upload(client, auth)
    other_id = upload(client, auth, "other.csv", CSV.replace(b"TEST-1", b"TEST-2"))
    assert run_one(cfg, engine) and run_one(cfg, engine)
    url = f"{API}/documents/{doc_id}"
    original = client.get(url, auth=auth).json()["invoices"][0]
    other = client.get(f"{API}/documents/{other_id}/results", auth=auth).json()["invoices"][0]
    comparison = client.post(
        f"{API}/reconciliation", auth=auth, json={"left_id": original["id"], "right_id": other["id"]}
    ).json()
    inv_url = f"{API}/invoices/{original['id']}"
    edited = client.patch(
        inv_url,
        auth=auth,
        json={"version": 1, "changes": {"total": "13.00"}, "reason": "Reviewed against receipt"},
    ).json()
    with engine.begin() as c:
        c.execute(
            update(db.pages).where(db.pages.c.document_id == doc_id).values(text="Not original", details={})
        )
    body = {"reason": "Read the original again"}
    headers = {"Idempotency-Key": db.uid()}
    accepted = client.post(url + "/resubmit", auth=auth, json=body, headers=headers)
    assert accepted.status_code == 202 and accepted.json()["kind"] == "recheck"
    assert client.post(url + "/resubmit", auth=auth, json=body).status_code == 409
    assert client.get(url + "/status", auth=auth).json()["status"] == "completed"
    assert run_one(cfg, engine)
    history = client.get(url + "/runs", auth=auth).json()
    run = history["runs"][0]
    assert (run["status"], run["invoice_count"], run["pages_done"]) == ("completed", 1, 1)
    (entry,) = history["result"]["records"]
    assert entry["candidate"]["fields"]["supplier_name"] == "বাংলা সরবরাহ"
    assert entry["candidate"]["evidence"]["supplier_name"]["quote"] == "বাংলা সরবরাহ"
    assert (entry["current_invoice_id"], entry["current_version"]) == (original["id"], 2)
    assert entry["differences"] == [{"field": "total", "current": "13.00", "candidate": "12.50"}]
    assert client.get(inv_url, auth=auth).json() == edited
    assert client.get(url + "/pages/1", auth=auth).json()["text"] == "Not original"
    assert client.get(f"{API}/reconciliation/{comparison['id']}", auth=auth).json()["left_version"] == 1
    replay = client.post(url + "/resubmit", auth=auth, json=body, headers=headers)
    assert replay.json()["run_id"] == run["id"] and not run_one(cfg, engine)
    mismatch = client.post(url + "/resubmit", auth=auth, json={"reason": "Different action"}, headers=headers)
    assert mismatch.status_code == 409
    assert (
        client.get(f"{API}/documents/{other_id}/runs", params={"run_id": run["id"]}, auth=auth).status_code
        == 404
    )


def test_matrix_counts_all_documents_separately_from_rechecks_and_lists_actual_stages(workspace):
    client, auth, cfg, engine = workspace
    matrix_url = f"{API}/operations/matrix"
    assert client.get(matrix_url).status_code == 401
    empty = client.get(matrix_url, auth=auth).json()
    assert empty["summary"]["total"] == 0 and empty["active_jobs"] == []
    assert {r["format"] for r in empty["formats"]} == {"csv", "xls", "xlsx", "jpg", "png", "tiff", "pdf"}
    doc_id = upload(client, auth)
    assert run_one(cfg, engine)
    bad = upload(client, auth, "bad.png", b"not an image")
    assert run_one(cfg, engine)
    note = "Finance reviewer private note"
    submit = client.post(f"{API}/documents/{doc_id}/resubmit", json={"reason": note}, auth=auth)
    assert submit.status_code == 202
    from ledgerlens.worker import claim

    now = claim(cfg, engine)
    assert now["run_id"] == submit.json()["run_id"]
    queued = upload(client, auth, "pending.csv", CSV.replace(b"TEST-1", b"TEST-3"))
    response = client.get(matrix_url, auth=auth)
    result = response.json()
    assert "no-store" in response.headers["cache-control"]
    assert result["summary"] == {
        "total": 3,
        "queued": 1,
        "processing": 0,
        "completed": 1,
        "failed": 1,
        "needs_review": 1,
        "attention": 2,
    }
    assert result["rechecks"]["processing"] == 1 and result["active_total"] == 2
    by_format = {r["format"]: r for r in result["formats"]}
    assert by_format["csv"]["completed"] == 1 and by_format["csv"]["queued"] == 1
    assert by_format["png"]["failed"] == 1 and by_format["pdf"]["total"] == 0
    assert [r["document_id"] for r in result["active_jobs"]] == [doc_id, queued]
    timeline = result["active_jobs"][0]["timeline"]
    assert [e["stage"] for e in timeline] == ["recheck_queued", "recheck_started"]
    assert all(e["at"] for e in timeline) and result["as_of"]
    for private in (note, "বাংলা সরবরাহ", now["lease_id"], "sha256", bad, "percent", "eta_seconds"):
        assert private not in response.text


def test_recheck_is_fenced_and_an_unreadable_original_does_not_fail_the_document(workspace):
    from ledgerlens.operations import runs
    from ledgerlens.worker import LeaseLost, checkpoint, claim

    client, auth, cfg, engine = workspace
    doc_id = upload(client, auth)
    assert run_one(cfg, engine)
    url = f"{API}/documents/{doc_id}"
    before = client.get(url + "/results", auth=auth).json()
    run_id = client.post(url + "/resubmit", auth=auth, json={"reason": "Verify extraction"}).json()["run_id"]
    first = claim(cfg, engine)
    assert claim(cfg, engine) is None
    with engine.begin() as c:
        c.execute(update(runs).where(runs.c.id == run_id).values(lease_until=0))
    second = claim(cfg, engine)
    assert second["lease_id"] != first["lease_id"]
    with pytest.raises(LeaseLost), engine.begin() as c:
        checkpoint(c, cfg, first, status="completed", stage="completed")
    with engine.begin() as c:
        c.execute(update(runs).where(runs.c.id == run_id).values(lease_until=0))
    (cfg.storage / f"{doc_id}.csv").write_bytes(CSV.replace(b"12.50", b"12.51"))
    assert run_one(cfg, engine)
    run = client.get(url + "/runs", auth=auth).json()
    assert run["runs"][0]["status"] == "failed" and "checksum" in run["runs"][0]["error"]
    assert run["result"] is None and run["current"]["status"] == "completed"
    assert client.get(url + "/results", auth=auth).json() == before


def test_standalone_worker_initializes_run_tables_without_starting_the_api(tmp_path):
    database = tmp_path / "worker.sqlite"
    env = {
        "PATH": os.defpath,
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "backend"),
        "LEDGERLENS_DATA": str(tmp_path),
        "DATABASE_URL": f"sqlite:///{database}",
    }
    subprocess.run([sys.executable, "-m", "ledgerlens.worker", "--once"], env=env, timeout=45, check=True)
    with sqlite3.connect(database) as conn:
        assert {"processing_runs", "processing_candidates"} <= {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def test_cookie_csrf_key_scopes_and_single_use_request_contract(workspace, monkeypatch):
    client, auth, cfg, engine = workspace
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", auth[0])
    doc_id = upload(client, auth)
    assert run_one(cfg, engine)
    url = f"{API}/documents/{doc_id}"
    body = {"reason": "  Recheck these printed values  "}
    post = url + "/resubmit"
    assert client.post(post, json=body).status_code == 401
    assert client.get(url + "/runs").status_code == 401
    login = client.post(
        f"{API}/auth/login",
        json={"username": auth[0], "password": auth[1]},
        headers={"Origin": ORIGIN, "X-LedgerLens-Request": "browser"},
    )
    headers = {"Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"]}
    assert client.post(post, json=body, headers={"Origin": ORIGIN}).status_code == 403
    for invalid in (
        {"reason": "   "},
        {"reason": "abc\ndef"},
        {"reason": "x" * 401},
        {**body, "actor": "spoof"},
    ):
        assert client.post(post, json=invalid, headers=headers).status_code == 422
    assert client.post(post, json=body, headers={**headers, "X-Expected-Status": "failed"}).status_code == 409
    assert client.post(post, json=body, headers={**headers, "Idempotency-Key": "invalid"}).status_code == 422
    assert client.get(url + "/runs").json()["total"] == 0

    def issue(scopes):
        r = client.post(
            f"{API}/integrations/keys",
            headers=headers,
            json={"name": "Ops test", "scopes": scopes, "expires_in_days": 1},
        )
        assert r.status_code == 201
        return {"Authorization": "Bearer " + r.json()["secret"]}

    matrix_key = issue(["documents:read", "invoices:read"])
    submit_key = issue(["documents:reprocess"])
    history_key = issue(["documents:read", "invoices:read", "sources:read"])
    client.cookies.clear()
    assert client.get(f"{API}/operations/matrix", headers=matrix_key).status_code == 200
    assert client.get(url + "/runs", headers=matrix_key).status_code == 403
    assert client.post(post, json=body, headers=history_key).status_code == 403
    k = {**submit_key, "Idempotency-Key": db.uid()}
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: client.post(post, headers=k, json=body), range(2)))
    assert [r.status_code for r in replies] == [202, 202]
    assert replies[0].json() == replies[1].json()
    assert set(replies[0].json()) == {"run_id", "document_id", "kind", "status"}
    assert client.get(url + "/runs", headers=submit_key).status_code == 403
    history = client.get(url + "/runs", headers=history_key).json()
    assert history["total"] == 1 and history["runs"][0]["actor"].startswith("integration:")
    assert run_one(cfg, engine)
    replay = client.post(post, json={"reason": body["reason"].strip()}, headers=k)
    assert replay.status_code == 202 and replay.json()["status"] == "completed" and not run_one(cfg, engine)
    fresh = client.post(post, json=body, headers={**k, "Idempotency-Key": db.uid()})
    assert fresh.status_code == 202 and fresh.json()["run_id"] != replay.json()["run_id"]
