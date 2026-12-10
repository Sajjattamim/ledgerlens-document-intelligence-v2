"""Exercise confidentiality headers on the real API without a reverse proxy."""

import secrets

import pytest
from fastapi.testclient import TestClient
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings
from starlette.responses import Response

ORIGIN = "https://cache.test"


def assert_no_store(response):
    # A second, conflicting (e.g. public) field is not sufficient.
    assert response.headers.get_list("cache-control") == ["private, no-store"]


@pytest.fixture
def direct_api(tmp_path, monkeypatch, auth_database):
    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    report = tmp_path / "report.json"
    report.write_text("not JSON")  # Exercise the framework's generic 500; never use a real report.
    monkeypatch.setenv("LEDGERLENS_REPORT", str(report))
    video = tmp_path / "sample.mp4"
    video.write_bytes(bytes(range(32)))
    monkeypatch.setenv("LEDGERLENS_WALKTHROUGH", str(video))
    cfg = Settings(auth_database, tmp_path / "blobs", tmp_path / "reviewers.json")
    password = secrets.token_urlsafe(32)
    save_user(cfg.users, "reviewer", password)
    app = create_app(cfg)

    @app.get("/api/v1/test-cache-conflict", include_in_schema=False)
    def test_only_route():
        return Response(
            b"fixture", headers={"Cache-Control": "public, max-age=600", "Vary": "Accept-Language"}
        )

    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        yield client, password


def sign_in(client, password):
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN, "X-LedgerLens-Request": "browser"},
        json={"username": "reviewer", "password": password},
    )
    assert response.status_code == 200
    assert "set-cookie" in response.headers
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def test_document_reads_and_receipts_are_private_at_the_api(direct_api):
    client, password = direct_api
    headers = sign_in(client, password)
    collection = "/api/v1/documents"
    listing = client.get(collection)
    assert listing.status_code == 200
    assert_no_store(listing)
    receipt = client.post(collection, headers=headers, files={"files": ("sample.csv", b"id,total\nA,1\n")})
    assert receipt.status_code == 202
    assert_no_store(receipt)
    document_id = receipt.json()["documents"][0]["id"]
    detail = client.get(f"{collection}/{document_id}")
    assert detail.status_code == 200 and detail.json()["filename"] == "sample.csv"
    assert_no_store(detail)


def test_cache_policy_covers_denials_and_framework_errors(direct_api):
    client, password = direct_api
    denied = client.get("/api/v1/documents")
    assert denied.status_code == 401
    assert_no_store(denied)
    sign_in(client, password)
    cases = (
        (client.get("/api/v1/documents/missing"), 404),
        (client.get("/api/v1/documents?limit=0"), 422),
        (client.post("/api/v1/documents", headers={"Origin": "https://elsewhere.test"}), 403),
        (client.get("/api/v1/evaluation"), 500),
    )
    for response, expected in cases:
        assert response.status_code == expected
        assert_no_store(response)


def test_cache_policy_replaces_conflicts_without_changing_other_headers_or_bytes(direct_api):
    client, password = direct_api
    sample = client.get("/api/v1/test-cache-conflict")
    assert sample.content == b"fixture" and "Accept-Language" in sample.headers["vary"]
    assert_no_store(sample)
    chunk = client.get("/api/v1/walkthrough", auth=("reviewer", password), headers={"Range": "bytes=4-9"})
    assert chunk.status_code == 206 and chunk.content == bytes(range(4, 10))
    assert chunk.headers["content-range"] == "bytes 4-9/32"
    assert_no_store(chunk)
