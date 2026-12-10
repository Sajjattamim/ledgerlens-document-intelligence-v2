"""Exercise both download surfaces on the actual app using ordinary, freshly issued sessions."""

import hashlib
import secrets
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.sessions import return_path
from ledgerlens.settings import Settings

ORIGIN = "https://workspace.test"
ROUTE = "/api/v1/evaluation/training"
NAME = "ledgerlens-training-v1.zip"


@pytest.fixture
def training_site(tmp_path, monkeypatch):
    cfg = Settings(f"sqlite:///{tmp_path}/workspace.sqlite", tmp_path / "blobs", tmp_path / "accounts.json")
    passwords = {u: secrets.token_urlsafe(24) for u in ("reviewer", "trainer")}
    for u, p in passwords.items():
        save_user(cfg.users, u, p)
    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    monkeypatch.setenv("LEDGERLENS_REPORT", str(tmp_path / "reports" / "evaluation.json"))
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", "trainer")
    monkeypatch.chdir(tmp_path)
    with TestClient(create_app(cfg), base_url=ORIGIN) as client:
        yield client, passwords, tmp_path


def login(c, pw, user):
    response = c.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN, "X-LedgerLens-Request": "browser"},
        json={"username": user, "password": pw[user]},
    )
    assert response.status_code == 200


@pytest.mark.parametrize("url", [ROUTE, ROUTE + "/download"])
def test_package_never_revealed_by_unauthenticated_basic_or_nondesignated_user(training_site, url):
    client, pw, _ = training_site
    assert client.get(url).status_code == 401
    assert client.get(url, auth=("trainer", pw["trainer"])).status_code == 403
    login(client, pw, "reviewer")
    r = client.get(url)
    assert r.status_code == 403 and "no-store" in r.headers["cache-control"]
    assert NAME not in r.text


def test_download_matches_report_and_revocation_is_immediate(training_site, monkeypatch):
    client, pw, home = training_site
    login(client, pw, "trainer")
    # No release asset: never substitute fixtures, a public URL or zero counts.
    assert client.get(ROUTE).status_code == 503
    from training.package import package

    (home / "reports").mkdir()
    package(home / "reports" / "training")
    meta = client.get(ROUTE)
    file = client.get(ROUTE + "/download")
    assert meta.status_code == file.status_code == 200
    assert "no-store" in meta.headers["cache-control"] and "no-store" in file.headers["cache-control"]
    assert file.headers["content-type"] == "application/zip" and NAME in file.headers["content-disposition"]
    assert meta.json() == {
        "package": NAME,
        "sha256": hashlib.sha256(file.content).hexdigest(),
        "bytes": len(file.content),
        "model_trained": False,
        "dataset": "synthetic-role-selection-v1",
        "download_url": ROUTE + "/download",
        "splits": {"train": 66, "validation": 30, "test": 30},
    }
    assert ZipFile(BytesIO(file.content)).testzip() is None
    path = home / "reports" / "training" / NAME
    saved = path.read_bytes()
    path.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
    assert client.get(ROUTE + "/download").status_code == 503
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", "")
    assert client.get(ROUTE).status_code == 403


def test_training_is_an_exact_login_return_path():
    assert return_path("/evaluation/training") == "/evaluation/training"
    assert return_path("/evaluation/training/else") == "/dashboard"
