"""Browser-session policy on disposable SQLite or the guarded Unix-socket PostgreSQL fixture.

Run on PostgreSQL: PYTEST_ADDOPTS=tests/test_session_activity.py bash scripts/check_postgres_auth.sh
"""

import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from queue import Queue
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from ledgerlens import sessions
from ledgerlens.accounts import account_version, save_user
from ledgerlens.api import create_app
from ledgerlens.db import browser_sessions
from ledgerlens.settings import Settings
from sqlalchemy import func, select

ORIGIN = "https://ledger.test"
ACTIVITY = "/api/v1/auth/activity"
GATEWAY = "/api/v1/auth/gateway"
SESSION = "/api/v1/session"


@pytest.fixture
def workspace(tmp_path, monkeypatch, auth_database):
    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    cfg = Settings(auth_database, tmp_path / "blobs", tmp_path / "users.json")
    password = secrets.token_urlsafe(24)
    save_user(cfg.users, "reviewer", password)
    app = create_app(cfg)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, cfg, password, app.state.db


@pytest.fixture
def clock(monkeypatch):
    # Move only the session policy's wall clock, not cookie expiry or the test runner's timers.
    clock = SimpleNamespace(now=time.time())
    monkeypatch.setattr(sessions, "time", SimpleNamespace(time=lambda: clock.now, monotonic=time.monotonic))
    return clock


def signin(client, password):
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN, "X-LedgerLens-Request": "browser"},
        json={"username": "reviewer", "password": password},
    )
    assert response.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def timestamps(engine):
    with engine.connect() as conn:
        s = browser_sessions.c
        return conn.execute(select(s.issued_at, s.last_seen, s.expires_at)).one()


def test_passive_workspace_requests_expire_at_the_original_idle_deadline(
    workspace, clock, tmp_path, monkeypatch
):
    client, _, password, engine = workspace
    clip = tmp_path / "walkthrough.mp4"
    clip.write_bytes(b"synthetic media for range reads")
    monkeypatch.setenv("LEDGERLENS_WALKTHROUGH", str(clip))
    headers = signin(client, password)
    uploaded = client.post(
        "/api/v1/documents", files={"files": ("example.csv", b"id,total\n1,2\n")}, headers=headers
    )
    assert uploaded.status_code == 202
    doc = uploaded.json()["documents"][0]["id"]
    issued = clock.now
    deadlines = timestamps(engine)
    # A tab can keep polling and prefetching right up to the idle boundary.
    for age in (90, sessions.IDLE - 1):
        clock.now = issued + age
        read_headers = {} if age == 90 else {"Purpose": "prefetch"}
        for path, status in (
            (GATEWAY, 204),  # Caddy forward_auth
            (SESSION, 200),  # Next page guard and lazy CSRF fetch
            ("/api/v1/documents", 200),
            (f"/api/v1/documents/{doc}/status", 200),
            (f"/api/v1/documents/{doc}/pages/1/preview", 404),  # no rendered page yet
            ("/api/v1/operations/matrix", 200),
            ("/api/v1/assistant/status", 200),
        ):
            assert client.get(path, headers=read_headers).status_code == status
            assert timestamps(engine) == deadlines, path
        media = client.get("/api/v1/walkthrough", headers={**read_headers, "Range": "bytes=0-3"})
        assert media.status_code == 206 and timestamps(engine) == deadlines
    clock.now = issued + sessions.IDLE
    assert client.get(SESSION).status_code == 401
    assert client.get(GATEWAY, follow_redirects=False).status_code == 303


def test_only_a_browser_session_with_origin_and_csrf_can_report_activity(workspace, clock):
    client, _, password, engine = workspace
    anonymous = client.post(ACTIVITY)
    basic = client.post(ACTIVITY, auth=("reviewer", password))
    bearer = client.post(ACTIVITY, headers={"Authorization": "Bearer not-a-browser"})
    assert (anonymous.status_code, basic.status_code, bearer.status_code) == (401, 403, 403)
    good = signin(client, password)
    original = timestamps(engine)
    clock.now += 90
    for headers in (
        {},
        {"Origin": ORIGIN},
        {"X-CSRF-Token": good["X-CSRF-Token"]},
        {**good, "Origin": "https://elsewhere.invalid"},
        {**good, "Sec-Fetch-Site": "cross-site"},
        {**good, "X-CSRF-Token": "wrong-session"},
        {**good, "Authorization": "Bearer not-a-browser"},
    ):
        rejected = client.post(ACTIVITY, headers=headers)
        assert rejected.status_code == 403
        assert timestamps(engine) == original
    assert client.post("/api/v1/auth/logout", headers={"Origin": ORIGIN}).status_code == 403
    assert client.get(ACTIVITY).status_code == 405
    assert timestamps(engine) == original
    receipt = client.post(ACTIVITY, headers=good)
    body_size = len(receipt.content)
    sets_cookie = "set-cookie" in receipt.headers
    assert (receipt.status_code, body_size, sets_cookie) == (204, 0, False)
    assert "no-store" in receipt.headers["cache-control"]
    renewed = (original.issued_at, clock.now, original.expires_at)
    assert timestamps(engine) == renewed
    clock.now += 1
    duplicate = client.post(ACTIVITY, headers=good)
    assert duplicate.status_code == 204 and timestamps(engine) == renewed


def test_activity_is_scoped_to_one_browser_session(workspace, clock):
    client, _, password, _ = workspace
    inactive = signin(client, password)
    inactive_cookie = {"Cookie": f"{sessions.COOKIE}={client.cookies.get(sessions.COOKIE)}"}
    client.cookies.clear()  # Independent login to the same account, not a rotation.
    current = signin(client, password)
    clock.now += sessions.IDLE - 1
    mismatched = client.post(ACTIVITY, headers=inactive)
    signal = client.post(ACTIVITY, headers=current)
    assert (mismatched.status_code, signal.status_code) == (403, 204)
    clock.now += 1
    idle = client.get(SESSION, headers=inactive_cookie)
    active = client.get(SESSION)
    assert (idle.status_code, active.status_code) == (401, 200)


def test_reviewer_can_work_past_idle_but_never_past_absolute_expiry(workspace, clock):
    client, _, password, engine = workspace
    headers = signin(client, password)
    issued, _, expires = timestamps(engine)
    assert expires == issued + 8 * 3600 and sessions.IDLE == 30 * 60
    # Regular, explicit interactions keep this same session valid for hours.
    for elapsed in range(1200, sessions.TTL, 1200):
        clock.now = issued + elapsed
        signal = client.post(ACTIVITY, headers=headers)
        assert signal.status_code == 204
        assert timestamps(engine) == (issued, clock.now, expires)
    clock.now = expires
    expired = client.post(ACTIVITY, headers=headers)
    assert expired.status_code == 401
    assert client.get(SESSION).status_code == 401
    signin(client, password)
    assert client.get(SESSION).status_code == 200


@pytest.mark.parametrize("reason", ["idle", "logout", "relogin", "rotation", "removal"])
def test_activity_cannot_revive_an_invalid_session(workspace, clock, reason):
    client, cfg, password, _ = workspace
    headers = signin(client, password)
    if reason == "idle":
        clock.now += sessions.IDLE
    elif reason in {"logout", "relogin"}:
        token = client.cookies.get(sessions.COOKIE)
        if reason == "logout":
            logged_out = client.post("/api/v1/auth/logout", headers=headers)
            assert logged_out.status_code == 204
        else:
            signin(client, password)  # A login carrying an existing cookie replaces that session.
            assert client.get(SESSION).status_code == 200
        headers["Cookie"] = f"{sessions.COOKIE}={token}"
    elif reason == "rotation":
        save_user(cfg.users, "reviewer", secrets.token_urlsafe(24))
    else:
        cfg.users.write_text("{}")
    activity = client.post(ACTIVITY, headers=headers)
    session = client.get(SESSION, headers=headers)
    assert activity.status_code == session.status_code == 401


def test_new_session_survives_tied_issue_times(workspace, clock, monkeypatch):
    _, cfg, _, engine = workspace
    auth = sessions.BrowserAuth(cfg, engine)
    version = account_version(cfg.users, "reviewer")
    # Give the ninth login the lowest sort key at the same clock tick.
    tokens = sorted((secrets.token_urlsafe(32) for _ in range(9)), key=sessions.digest, reverse=True)
    issued = iter(tokens)
    monkeypatch.setattr(sessions, "secrets", SimpleNamespace(token_urlsafe=lambda _: next(issued)))
    for _ in tokens:
        auth.create_session("reviewer", version, None)
    survivors = [auth.session_user(t) is not None for t in tokens]
    assert survivors == [True] * 7 + [False, True]


def test_overlapping_issuance_keeps_eight_sessions_per_account(workspace, clock):
    _, cfg, _, engine = workspace
    user = "reviewer"
    version = account_version(cfg.users, user)
    auth = sessions.BrowserAuth(cfg, engine)
    save_user(cfg.users, "peer", secrets.token_urlsafe(24))
    peer_version = account_version(cfg.users, "peer")
    peer = auth.create_session("peer", peer_version, None)
    prior = []
    for _ in range(7):
        clock.now += 1
        prior.append(auth.create_session(user, version, None))

    def issue_in(conn, username=user, verified=version):
        # Run the real issuer against a caller-owned transaction so we can control its commit.
        db = SimpleNamespace(begin=lambda: nullcontext(conn))
        return sessions.BrowserAuth(cfg, db).create_session(username, verified, None)

    started = Queue()
    postgres = engine.dialect.name == "postgresql"

    def compete():
        with engine.begin() as conn:
            if postgres:
                conn.exec_driver_sql("SET LOCAL statement_timeout = '10s'")
            started.put(conn.scalar(select(func.pg_backend_pid())) if postgres else None)
            return issue_in(conn)

    with ThreadPoolExecutor(1) as pool:
        with engine.begin() as holder:
            clock.now += 1
            first = issue_in(holder)
            if postgres:
                # A different account must still be able to sign in while this lock is held.
                with engine.begin() as independent:
                    independent.exec_driver_sql("SET LOCAL statement_timeout = '5s'")
                    issue_in(independent, "peer", peer_version)
            clock.now += 1
            other = pool.submit(compete)
            waiter_pid = started.get(timeout=5)
            if postgres:
                # Let the second transaction finish or reach its actual lock wait before commit.
                pid = holder.scalar(select(func.pg_backend_pid()))
                deadline = time.monotonic() + 5
                while not other.done() and pid not in holder.scalar(
                    select(func.pg_blocking_pids(waiter_pid))
                ):
                    if time.monotonic() >= deadline:
                        pytest.fail("Timed out waiting for issuance contention")
                    time.sleep(0.01)
                clock.now += 1
        second = other.result(timeout=10)

    with engine.connect() as conn:
        s = browser_sessions.c
        kept = dict(conn.execute(select(s.token_hash, s.issued_at).where(s.username == user)).all())
        count = len(kept)
        assert count == 8
        expected = {sessions.digest(t) for t in [*prior[1:], first, second]}
        correct_survivors = kept.keys() == expected
        assert correct_survivors, "Only the oldest session should have been evicted"
        if postgres:
            issued_after_lock = kept[sessions.digest(second)] == clock.now
            assert issued_after_lock, "The wait must not use up the new session's lifetime"
    peer_user = auth.session_user(peer)
    assert peer_user == "peer"
