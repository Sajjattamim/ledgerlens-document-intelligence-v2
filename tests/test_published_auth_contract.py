"""Keep the published API contract aligned with the mounted application."""

import json
from pathlib import Path

import pytest
from ledgerlens.api import create_app
from ledgerlens.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
ACTIVITY = "/api/v1/auth/activity"


@pytest.fixture
def schema(tmp_path):
    app = create_app(Settings("sqlite:///:memory:", tmp_path / "files", tmp_path / "users.json"))
    try:
        yield app.openapi()
    finally:
        app.state.db.dispose()


def test_activity_contract_requires_only_a_csrf_protected_browser_session(schema):
    operation = schema["paths"][ACTIVITY]["post"]
    assert operation["security"] == [{"BrowserSession": []}]
    assert "Origin" in operation["x-browser-session-csrf"]
    assert "X-CSRF-Token" in operation["x-browser-session-csrf"]
    assert "content" not in operation["responses"]["204"]
    assert "requestBody" not in operation


def test_checked_in_contract_matches_the_mounted_application(schema):
    published = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert ACTIVITY in published["paths"]
    assert published == schema
