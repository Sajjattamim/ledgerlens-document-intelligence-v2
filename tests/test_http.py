"""HTTP and durable-queue behavior; all fixture identities are created per test."""

import secrets

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_env(tmp_path):
    from ledgerlens.accounts import save_user
    from ledgerlens.api import create_app
    from ledgerlens.settings import Settings

    cfg = Settings(f"sqlite:///{tmp_path}/work.db", tmp_path / "uploads", tmp_path / "team.json")
    password = secrets.token_urlsafe(22)
    save_user(cfg.users, "operator", password)
    app = create_app(cfg)
    with TestClient(app) as client:
        yield client, ("operator", password), cfg, app.state.db
    app.state.db.dispose()


def test_auth_required_before_documents_are_listed(app_env):
    client, auth, _, _ = app_env
    assert client.get("/health/live").status_code == 200
    assert client.get("/api/v1/documents").status_code == 401
    assert client.get("/api/v1/documents", auth=auth).json()["summary"]["total"] == 0


def test_upload_is_durable_idempotent_and_atomic(app_env):
    client, auth, cfg, _ = app_env
    path = "/api/v1/documents"
    data = b"invoice_number,supplier_name,currency,total\nTEST-701,Example Mobile,GBP,66.20\n"

    def item(name):
        return ("files", (name, data, "text/csv"))

    bad = client.post(path, auth=auth, files=[item("good.csv"), item("unknown.exe")])
    assert bad.status_code == 415
    assert client.get(path, auth=auth).json()["total"] == 0
    assert not list(cfg.storage.glob("*.csv"))
    first = client.post(path, auth=auth, files=[item("example.csv"), item("copy.csv")])
    assert first.status_code == 202, first.text
    docs = first.json()["documents"]
    assert docs[0]["id"] == docs[1]["id"]
    assert docs[0]["status"] == "queued" and docs[1]["duplicate"]
    assert len(list(cfg.storage.glob("*.csv"))) == 1
    assert client.get(path, auth=auth).json()["summary"]["queued"] == 1
    assert client.get(f"{path}/{docs[0]['id']}/history", auth=auth).json()["events"][0]["stage"] == "queued"


def test_cross_origin_mutation_is_refused(app_env):
    client, auth, _, _ = app_env
    response = client.post(
        "/api/v1/documents",
        auth=auth,
        headers={"Origin": "https://unrelated.example"},
        files={"files": ("sample.csv", b"total\n12.00\n")},
    )
    assert response.status_code == 403


def test_source_is_not_served_as_active_content(app_env):
    client, auth, _, _ = app_env
    assert client.get("/api/v1/documents/unknown/pages/1/preview", auth=auth).status_code == 404
    assert client.get("/api/v1/documents/unknown/original", auth=auth).status_code == 404


def test_worker_failure_and_retry_recorded(app_env):
    from ledgerlens.worker import run_one

    client, auth, cfg, db = app_env
    created = client.post(
        "/api/v1/documents", auth=auth, files={"files": ("broken.pdf", b"not a PDF")}
    ).json()["documents"][0]
    url = f"/api/v1/documents/{created['id']}"
    assert run_one(cfg, db)
    details = client.get(url, auth=auth).json()
    assert details["status"] == "failed" and details["error"]
    assert not details["invoices"]
    assert client.post(url + "/reprocess", auth=auth).status_code == 202
    assert client.post(url + "/reprocess", auth=auth).status_code == 409
    assert run_one(cfg, db)
    stages = [e["stage"] for e in client.get(url + "/history", auth=auth).json()["events"]]
    assert stages.count("failed") == 2
