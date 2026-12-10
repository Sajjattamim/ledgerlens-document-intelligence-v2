import secrets


import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings

ORIGIN = "https://ledger.test"
COOKIE = "__Host-ledgerlens_session"
LOGIN = "/api/v1/auth/login"
HEADERS = {"Origin": ORIGIN, "X-LedgerLens-Request": "browser"}


@pytest.fixture
def team(tmp_path, monkeypatch, auth_database):
    monkeypatch.setenv("LEDGERLENS_ORIGIN", ORIGIN)
    settings = Settings(auth_database, tmp_path / "blobs", tmp_path / "users.json")
    pw = secrets.token_urlsafe(24)
    save_user(settings.users, "reviewer", pw)
    app = create_app(settings)
    with TestClient(app, base_url=ORIGIN) as c:
        yield c, settings, pw, app.state.db


def login(c, pw):
    return c.post(LOGIN, json={"username": "reviewer", "password": pw}, headers=HEADERS)


def test_existing_user_signs_in_without_creating_any_account(team):
    c, cfg, pw, db = team
    before = cfg.users.read_bytes()
    r = login(c, pw)
    assert r.status_code == 200, (r.status_code, r.text[:70])
    assert r.json()["user"] == "reviewer" and r.json()["workspace"] == "LedgerLens"
    csrf = r.json()["csrf_token"]
    assert len(csrf) >= 40
    header = r.headers["set-cookie"].lower()
    assert all(
        x in header
        for x in ("__host-ledgerlens_session=", "httponly", "secure", "samesite=lax", "path=/", "max-age=")
    )
    assert "domain=" not in header
    assert "no-store" in r.headers["cache-control"]
    assert c.get("/api/v1/session").json() == r.json()
    assert c.get("/api/v1/documents").status_code == 200
    assert cfg.users.read_bytes() == before
    s = c.cookies.get(COOKIE)
    assert s not in r.text and pw not in r.text
    from ledgerlens.db import browser_sessions

    with db.connect() as conn:
        row = conn.execute(select(browser_sessions)).mappings().one()
        assert s not in str(row) and csrf not in str(row) and pw not in str(row)


def test_bad_credentials_share_response_and_do_not_enroll_or_leak(team):
    c, cfg, _, _ = team
    before = cfg.users.read_bytes()
    bad = secrets.token_urlsafe(20)
    for username in ("missing-user", "reviewer"):
        r = c.post(LOGIN, json={"username": username, "password": bad}, headers=HEADERS)
        assert r.status_code == 401 and bad not in r.text
        assert r.json() == {"detail": "Invalid username or password."}
        assert "set-cookie" not in r.headers and "Basic" not in r.headers.get("www-authenticate", "")
    bad_shape = c.post(LOGIN, json={"username": {"unexpected": bad}, "password": bad}, headers=HEADERS)
    assert bad_shape.status_code in (400, 422) and bad not in bad_shape.text
    assert (
        c.post(
            "/api/v1/auth/signup", json={"username": "missing-user", "password": bad}, headers=HEADERS
        ).status_code
        == 404
    )
    assert cfg.users.read_bytes() == before


def test_cross_site_login_and_oversized_login_rejected_before_password_check(team):
    c, _, pw, _ = team
    data = {"username": "reviewer", "password": pw}
    for headers in (
        {},
        {"Origin": ORIGIN},
        {**HEADERS, "Origin": "https://elsewhere.example"},
        {**HEADERS, "Sec-Fetch-Site": "cross-site"},
    ):
        assert c.post(LOGIN, json=data, headers=headers).status_code == 403
    assert c.post(LOGIN, data=data, headers=HEADERS).status_code == 415
    huge = c.post(LOGIN, json={**data, "x": "x" * 9000}, headers=HEADERS)
    assert huge.status_code == 413 and pw not in huge.text


def test_cookie_mutations_require_origin_and_csrf_and_logout_revokes_session(team):
    c, _, pw, _ = team
    r = login(c, pw)
    assert r.status_code == 200
    csrf = r.json()["csrf_token"]
    old = c.cookies.get(COOKIE)
    files = {"files": ("statement.csv", b"invoice_number,total\nSYN-1,1.00\n")}
    for headers in (
        {},
        {"Origin": ORIGIN},
        {"X-CSRF-Token": csrf},
        {"Origin": "https://elsewhere.example", "X-CSRF-Token": csrf},
        {"Origin": ORIGIN, "X-CSRF-Token": "invalid"},
    ):
        assert c.post("/api/v1/documents", files=files, headers=headers).status_code == 403
    good = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    assert c.post("/api/v1/documents", files=files, headers=good).status_code == 202
    assert c.post("/api/v1/auth/logout", headers={"Origin": ORIGIN}).status_code == 403
    out = c.post("/api/v1/auth/logout", headers=good)
    assert out.status_code == 204 and "max-age=0" in out.headers["set-cookie"].lower()
    assert c.get("/api/v1/session", headers={"Cookie": f"{COOKIE}={old}"}).status_code == 401


def test_rotation_removal_and_expiry_invalidate_browser_sessions(team):
    c, cfg, pw, db = team
    from ledgerlens.db import browser_sessions

    assert login(c, pw).status_code == 200
    later = secrets.token_urlsafe(24)
    save_user(cfg.users, "reviewer", later)
    assert c.get("/api/v1/documents").status_code == 401
    assert login(c, later).status_code == 200
    with db.begin() as conn:
        conn.execute(update(browser_sessions).values(expires_at=0))
    assert c.get("/api/v1/session").status_code == 401
    assert login(c, later).status_code == 200
    cfg.users.write_text("{}")
    assert c.get("/api/v1/session").status_code == 401


def test_throttle_and_explicit_basic_clients(team):
    c, _, pw, _ = team
    assert "Basic" not in c.get("/api/v1/session").headers.get("www-authenticate", "")
    assert c.get("/api/v1/session", auth=("reviewer", pw)).json()["user"] == "reviewer"
    statuses = [login(c, "wrong").status_code for _ in range(12)]
    assert statuses[0] == 401 and 429 in statuses


def test_gateway_redirects_to_form_only_for_fixed_local_deep_links(team):
    c, _, pw, _ = team
    from urllib.parse import urlsplit, parse_qs

    uri = "/reconciliation?result=815aceb1-d23e-4361-982e-e2a72db1271b"
    for target, expected in [
        (uri, uri),
        ("//elsewhere.example", "/dashboard"),
        ("/login", "/dashboard"),
        ("/api/v1/session", "/dashboard"),
    ]:
        r = c.get("/api/v1/auth/gateway", headers={"X-Forwarded-Uri": target}, follow_redirects=False)
        dest = urlsplit(r.headers.get("location", ""))
        assert (
            r.status_code == 303
            and not dest.netloc
            and dest.path == "/login"
            and parse_qs(dest.query)["next"] == [expected]
        )
    assert login(c, pw).status_code == 200
    r = c.get("/api/v1/auth/gateway", headers={"X-Forwarded-Uri": uri})
    assert r.status_code == 204 and not r.content
