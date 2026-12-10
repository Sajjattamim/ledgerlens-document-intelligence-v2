"""The admin register must never page a live credential out of reach."""

import time
from uuid import UUID

from ledgerlens.integrations import keys
from sqlalchemy import insert, update
from test_integration_keys import BASE, issue, signin, workspace

__all__ = ["workspace"]  # Register the shared SQLite / isolated PostgreSQL fixture in this module.


def seed_history(db, count):
    # Adjacent creation times are deliberately much closer than the wire timestamp's
    # millisecond precision; ties span page boundaries. IDs alone are not time ordered.
    base = int(time.time()) - 3600
    rows = [
        {
            "id": str(UUID(int=count - i)),
            "prefix": f"history-{i}",
            "secret_hash": "0" * 64,
            "name": f"Archived workflow {i}",
            "scopes": ["events:read"],
            "created_by": "owner",
            "created_at": base + (i // 4) / 10000,
            "expires_at": base + (7200 if i % 2 else 1),
            "revoked_at": base + 1 if i % 2 else None,
        }
        for i in range(count)
    ]
    with db.begin() as conn:
        conn.execute(update(keys).values(created_at=base - 1))  # existing live key predates history
        conn.execute(insert(keys), rows)
    return [r["id"] for r in sorted(rows, key=lambda r: (r["created_at"], r["id"]), reverse=True)]


def test_old_active_key_remains_listed_and_revocable(workspace):
    client, _, password, db = workspace
    issued, headers = issue(client, password, ["events:read"])
    live_id = issued["key"]["id"]
    history = seed_history(db, 503)

    listing = client.get(BASE + "/keys")
    assert listing.status_code == 200
    first = listing.json()
    ids = [k["id"] for k in first["keys"]]
    assert live_id in ids
    assert first["active_count"] == 1 and ids == [live_id, *history[:25]]
    assert first["next_inactive_cursor"] and "no-store" in listing.headers["cache-control"]
    assert all(set(k) == set(issued["key"]) for k in first["keys"])
    leaked_secret = issued["secret"] in listing.text
    assert not leaked_secret  # Don't print credential-bearing values in a failure diff.

    revoked = client.post(f"{BASE}/keys/{live_id}/revoke", headers=headers)
    assert revoked.status_code == 200 and revoked.json()["key"]["revoked_at"]
    refreshed = client.get(BASE + "/keys").json()
    assert refreshed["active_count"] == 0
    assert [k["id"] for k in refreshed["keys"]] == history[:25]
    # The now-revoked key is the oldest history entry. It must still be reachable beyond row 500.
    expected = [*history, live_id]
    for offset in range(25, len(expected), 100):
        cursor = refreshed["next_inactive_cursor"]
        assert cursor
        refreshed = client.get(
            BASE + "/keys", params={"inactive_limit": 100, "inactive_cursor": cursor}
        ).json()
        assert [k["id"] for k in refreshed["keys"]] == expected[offset : offset + 100]
    assert refreshed["next_inactive_cursor"] is None
    assert refreshed["keys"][-1] == revoked.json()["key"]
    client.cookies.clear()
    token = {"Authorization": "Bearer " + issued["secret"]}
    assert client.get(BASE + "/whoami", headers=token).status_code == 401


def test_cursor_pages_ties_without_skipping_or_displacing_active_keys(workspace):
    client, _, password, db = workspace
    live = [issue(client, password, ["events:read"])[0]["key"]["id"] for _ in range(3)]
    history = seed_history(db, 8)
    # Two inactive slots per page, independent of the three (equally old) active keys.
    params = {"inactive_limit": 2}
    for offset in range(0, len(history), 2):
        response = client.get(BASE + "/keys", params=params)
        assert response.status_code == 200
        page = response.json()
        assert page["active_count"] == len(live)
        assert [k["id"] for k in page["keys"]] == sorted(live, reverse=True) + history[offset : offset + 2]
        if offset + 2 == len(history):
            assert page["next_inactive_cursor"] is None  # exact final page, no spurious extra click
        else:
            params["inactive_cursor"] = page["next_inactive_cursor"]
            assert params["inactive_cursor"]
        if offset == 0:
            # A new revocation ahead of the cursor must not repeat the last item of page one.
            newer, headers = issue(client, password, ["events:read"])
            assert client.post(f"{BASE}/keys/{newer['key']['id']}/revoke", headers=headers).status_code == 200

    exhausted = client.get(BASE + "/keys", params={"inactive_cursor": history[-1]}).json()
    assert [k["id"] for k in exhausted["keys"]] == sorted(live, reverse=True)
    assert exhausted["next_inactive_cursor"] is None


def test_only_admin_sessions_can_read_or_act_on_history_pages(workspace):
    client, _, password, db = workspace
    issued, _ = issue(client, password, ["events:read"])
    (anchor, _) = seed_history(db, 2)
    path = BASE + "/keys"
    params = {"inactive_cursor": anchor, "inactive_limit": 1}
    revoke = f"{path}/{issued['key']['id']}/revoke"
    staff = signin(client, "staff", password)
    for cursor in (anchor, "unknown"):
        listing = client.get(path, params={**params, "inactive_cursor": cursor})
        page = listing.json()
        assert listing.status_code == 200 and "no-store" in listing.headers["cache-control"]
        assert set(page) == {"keys", "can_manage", "scope_catalog", "base_path"}
        assert page["keys"] == [] and page["can_manage"] is False
    assert client.post(revoke, headers=staff).status_code == 403
    client.cookies.clear()
    assert client.get(path, params=params).status_code == 401
    token = {"Authorization": "Bearer " + issued["secret"]}
    for credentials in ({"auth": ("owner", password)}, {"headers": token}):
        assert client.get(path, params=params, **credentials).status_code == 403
        assert client.post(revoke, **credentials).status_code == 403


def test_history_limit_and_cursor_are_validated(workspace):
    client, _, password, _ = workspace
    issued, _ = issue(client, password, ["events:read"])
    for invalid in [
        {"inactive_limit": 0},
        {"inactive_limit": 101},
        {"inactive_limit": "all"},
        {"inactive_cursor": ""},
        {"inactive_cursor": "unknown"},
        {"inactive_cursor": issued["key"]["id"]},  # active IDs cannot anchor inactive history
    ]:
        assert client.get(BASE + "/keys", params=invalid).status_code == 422
    page = client.get(BASE + "/keys", params={"inactive_limit": 100}).json()
    assert page["keys"] == [issued["key"]] and page["next_inactive_cursor"] is None
