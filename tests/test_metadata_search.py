import secrets
from fastapi.testclient import TestClient


def test_corrected_identifiers_are_searchable_without_fabricating_page_evidence(tmp_path):
    from ledgerlens.api import create_app
    from ledgerlens.accounts import save_user
    from ledgerlens.db import documents, invoices, pages
    from ledgerlens.settings import Settings
    from sqlalchemy import insert

    cfg = Settings(f"sqlite:///{tmp_path}/w.db", tmp_path / "blobs", tmp_path / "users")
    user = ("reviewer", secrets.token_urlsafe(22))
    save_user(cfg.users, *user)
    app = create_app(cfg)
    with TestClient(app) as client, app.state.db.begin() as c:
        d = c.execute(
            insert(documents).values(
                filename="sample.csv", sha256="0" * 64, bytes=10, format="csv", status="completed"
            )
        ).inserted_primary_key[0]
        c.execute(
            insert(pages).values(
                document_id=d,
                number=1,
                label="Sheet",
                method="csv",
                text="Invoice Number: WRONG123",
                details={},
            )
        )
        c.execute(
            insert(invoices).values(
                document_id=d,
                fields={"invoice_number": "CORRECT123", "currency": "USD"},
                original_fields={"invoice_number": "WRONG123"},
                method="rules",
                evidence={},
                line_items=[],
                issues=[],
                first_page=1,
                last_page=1,
                version=2,
            )
        )
        c.commit()
        found = client.get("/api/v1/search", params={"q": "CORRECT123", "mode": "keyword"}, auth=user)
        assert found.status_code == 200, found.text
        hits = found.json()["results"]
        assert hits and hits[0]["document_id"] == d
        assert "current invoice" in hits[0]["label"].lower() and "CORRECT123" in hits[0]["snippet"]
        source = client.get(f"/api/v1/documents/{d}/pages/1", auth=user).json()
        assert "CORRECT123" not in source["text"]
        filtered = client.get("/api/v1/documents", params={"invoice_number": "WRONG123"}, auth=user).json()
        assert filtered["total"] == 0
        assert (
            client.get("/api/v1/documents", params={"invoice_number": "CORRECT123"}, auth=user).json()[
                "total"
            ]
            == 1
        )
