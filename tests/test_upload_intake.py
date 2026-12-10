"""Enforce upload resource budgets using ordinary, tiny in-process multipart requests."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from tempfile import SpooledTemporaryFile
from threading import Event

import pytest
from fastapi.testclient import TestClient
from ledgerlens import api
from ledgerlens.accounts import save_user
from ledgerlens.settings import Settings
from starlette import formparsers

URL = "/api/v1/documents"


@pytest.fixture
def intake(tmp_path, monkeypatch, auth_database):
    cfg = Settings(auth_database, tmp_path / "files", tmp_path / "users.json", max_file=8, max_request=2048)
    auth = ("reviewer", secrets.token_urlsafe(24))
    save_user(cfg.users, *auth)
    spools = []

    class MeasuredSpool(SpooledTemporaryFile):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.peak = 0
            spools.append(self)

        def write(self, data):
            n = super().write(data)
            self.peak = max(self.peak, self.tell())
            return n

    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", MeasuredSpool)
    with TestClient(api.create_app(cfg)) as client:
        yield client, auth, cfg, spools


def part(name, data):
    return "files", (name, data, "text/csv")


def test_per_file_budget_applies_to_the_spool_not_just_final_storage(intake):
    client, auth, cfg, spools = intake
    a = part("first.csv", b"total\n1\n")
    b = part("second.csv", b"total\n22\n")
    result = client.post(URL, files=[a, b], auth=auth)
    assert result.status_code == 413
    assert spools and all(s.closed and s.peak <= cfg.max_file for s in spools)
    assert not list(cfg.storage.iterdir())
    assert client.get(URL, auth=auth).json()["total"] == 0
    # Both individually fit, even though their combined data exceeds one file's limit.
    exact = client.post(URL, files=[a, part("second.csv", b"total\n2\n")], auth=auth)
    assert exact.status_code == 202 and len(exact.json()["documents"]) == 2
    assert all(s.closed and s.peak <= cfg.max_file for s in spools)


def test_two_active_intakes_leave_other_requests_unspooled_until_retry(intake, monkeypatch):
    client, auth, _, spools = intake
    arrived = Queue()
    release = Event()
    original = api.accept

    def held(cfg, db, files):
        if files[0].filename in {"a.csv", "b.csv"}:
            arrived.put(True)
            assert release.wait(20), "test did not release its two local uploads"
        return original(cfg, db, files)

    monkeypatch.setattr(api, "accept", held)

    def send(letter):
        return client.post(URL, files=[part(f"{letter}.csv", f"id\n{letter}\n".encode())], auth=auth)

    with ThreadPoolExecutor(2) as pool:
        pending = [pool.submit(send, name) for name in ("a", "b")]
        try:
            for _ in pending:
                arrived.get(timeout=15)
            before = len(spools)
            busy = send("c")
            assert busy.status_code == 503 and int(busy.headers["Retry-After"]) > 0
            assert len(spools) == before
            assert client.get(URL, auth=auth).status_code == 200
        finally:
            release.set()
        assert all(f.result(timeout=15).status_code == 202 for f in pending)
    assert send("c").status_code == 202
    assert all(s.closed for s in spools)


def test_invalid_and_unauthenticated_submissions_leave_intake_available(intake):
    client, auth, cfg, spools = intake
    good = part("sample.csv", b"id\n1\n")
    assert client.post(URL, files=[good]).status_code == 401
    assert client.post(URL, json={"files": []}, auth=auth).status_code == 422
    assert not spools

    # A normal text field is not a supported attachment. The preceding file must close, too.
    bad = client.post(URL, files=[good, ("note", (None, "sample"))], auth=auth)
    assert bad.status_code == 400
    assert spools and all(s.closed for s in spools)
    assert not list(cfg.storage.iterdir())
    assert client.post(URL, files=[good], auth=auth).status_code == 202
    assert all(s.closed for s in spools)
