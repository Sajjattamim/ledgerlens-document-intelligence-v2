"""The release walkthrough is opt-in and requires the same credentials as the workspace."""

from pathlib import Path
import secrets
from fastapi.testclient import TestClient
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings


def test_walkthrough_is_protected_and_supports_video_ranges(tmp_path, monkeypatch):
    cfg = Settings(f"sqlite:///{tmp_path}/data.db", tmp_path / "blobs", tmp_path / "users.json")
    auth = ("team", secrets.token_urlsafe(23))
    save_user(cfg.users, *auth)
    movie = tmp_path / "walkthrough.mp4"
    monkeypatch.setenv("LEDGERLENS_WALKTHROUGH", str(movie))
    with TestClient(create_app(cfg)) as c:
        path = "/api/v1/walkthrough"
        assert c.get(path).status_code == 401
        assert c.get(path, auth=auth).status_code == 404
        movie.write_bytes(bytes(range(32)))
        r = c.get(path, auth=auth, headers={"Range": "bytes=0-7"})
        assert r.status_code == 206 and r.content == bytes(range(8))
        assert r.headers["Content-Type"] == "video/mp4" and "no-store" in r.headers["Cache-Control"]
