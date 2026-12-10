"""Check the application factory actually mounts the secured feature routers."""

import secrets
from fastapi.testclient import TestClient
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings


def test_workspace_routes_on_actual_app(tmp_path, monkeypatch):
    origin = "https://workspace.test"
    monkeypatch.setenv("LEDGERLENS_ORIGIN", origin)
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "0")
    cfg = Settings(f"sqlite:///{tmp_path}/work.db", tmp_path / "blobs", tmp_path / "users.json")
    password = secrets.token_urlsafe(24)
    save_user(cfg.users, "reader", password)
    with TestClient(create_app(cfg), base_url=origin) as client:
        for path in ("/assistant/status", "/operations/matrix", "/integrations/keys"):
            assert client.get("/api/v1" + path).status_code == 401
        r = client.post(
            "/api/v1/auth/login",
            headers={"Origin": origin, "X-LedgerLens-Request": "browser"},
            json={"username": "reader", "password": password},
        )
        assert r.status_code == 200
        headers = {"Origin": origin, "X-CSRF-Token": r.json()["csrf_token"]}
        s = client.get("/api/v1/assistant/status")
        assert s.status_code == 200 and s.json()["inference_verified"] is False
        matrix = client.get("/api/v1/operations/matrix")
        assert matrix.status_code == 200 and matrix.json()["active_total"] == 0
        chat = client.post(
            "/api/v1/assistant/chat",
            headers=headers,
            json={"topic": "queue", "language": "en", "use_azure": False},
        )
        assert (
            chat.status_code == 200
            and chat.json()["summary"]["total"] == 0
            and chat.json()["actual_model"] is None
        )
        contract = client.get("/api/v1/openapi.json").json()["paths"]
        assert contract["/api/v1/assistant/status"]["get"]["security"] == [{"BrowserSession": []}]
        assert contract["/api/v1/operations/matrix"]["get"]["x-integration-scopes"] == ["documents:read"]
