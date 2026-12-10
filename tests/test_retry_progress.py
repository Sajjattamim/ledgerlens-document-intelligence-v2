"""Failed retries use committed pages and never publish over reviewed invoices."""

import pytest
import test_integration_keys as integration
from ledgerlens import db, finance, review, worker
from sqlalchemy import insert, select, update

workspace = integration.workspace
API = "/api/v1"
PROPOSALS = f"{API}/assistant/proposals"
CSV = b"invoice_number,supplier_name,currency,total\nTINY-7,Fable Paper,GBP,7.00\n"


@pytest.fixture
def bill(workspace, monkeypatch):
    client, cfg, password, engine = workspace
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "0")
    monkeypatch.setenv("LEDGERLENS_DISABLE_SEMANTIC", "1")
    headers = integration.signin(client, "staff", password)
    r = client.post(f"{API}/documents", files={"files": ("fiction.csv", CSV)}, headers=headers)
    assert r.status_code == 202
    return client, headers, cfg, engine, r.json()["documents"][0]["id"]


def propose(client, headers, doc_id):
    r = client.post(
        PROPOSALS,
        headers=headers,
        json={
            "action": "retry_document",
            "document_id": doc_id,
            "attempts": 1,
            "reason": "Recheck the fictional bill",
        },
    )
    assert r.status_code == 200
    return {"proposal_id": r.json()["proposal_id"], "confirmed": True}


def test_confirmed_retry_reports_only_this_documents_committed_pages(bill, monkeypatch):
    client, headers, cfg, engine, doc_id = bill

    def unavailable(*args):
        raise ValueError("Simulated validation failure")

    with monkeypatch.context() as m:
        m.setattr(finance, "validate", unavailable)
        assert worker.run_one(cfg, engine)
    with engine.begin() as c:
        page = c.execute(select(db.pages).where(db.pages.c.document_id == doc_id)).mappings().one()
        c.execute(update(db.documents).where(db.documents.c.id == doc_id).values(pages_done=7))
        other = c.execute(
            insert(db.documents).values(
                filename="other.csv", format="csv", bytes=4, sha256="0" * 64, status="completed"
            )
        ).inserted_primary_key[0]
        c.execute(
            insert(db.pages).values(
                document_id=other, number=1, label="Block 1", method="table", text="a,b", details={}
            )
        )
    r = client.post(PROPOSALS + "/confirm", headers=headers, json=propose(client, headers, doc_id))
    assert r.status_code == 200
    status = client.get(f"{API}/documents/{doc_id}/status").json()
    assert (status["stage"], status["pages_done"], status["attempts"]) == ("queued", 1, 1)
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(db.pages).where(db.pages.c.document_id == doc_id)).mappings().one() == page
        assert c.scalar(select(db.documents.c.invoice_count).where(db.documents.c.id == doc_id)) == 1


@pytest.mark.parametrize("path", ["assistant", "legacy"])
def test_retry_does_not_republish_an_invoice_with_a_reviewed_revision(bill, path):
    client, headers, cfg, engine, doc_id = bill
    doc = db.documents.c.id == doc_id
    if path == "assistant":
        # Prepare before it has any published records. Status + attempt will match at confirmation;
        # the arrival of reviewed data must independently invalidate the proposal.
        with engine.begin() as c:
            c.execute(update(db.documents).where(doc).values(status="failed", stage="failed", attempts=1))
        confirmation = propose(client, headers, doc_id)
        with engine.begin() as c:
            c.execute(update(db.documents).where(doc).values(status="queued", stage="queued", attempts=0))
    assert worker.run_one(cfg, engine)
    with engine.begin() as c:
        inv = c.execute(select(db.invoices.c.id)).scalar_one()
        review.change(c, inv, 1, {"total": "8.00"}, "Verified the printed total", "staff")
        c.execute(update(db.documents).where(doc).values(status="failed", stage="failed"))
        before = c.execute(select(db.invoices)).mappings().one()
        revision = c.execute(select(db.revisions)).mappings().one()
        page = c.execute(select(db.pages)).mappings().one()
        history_before = c.execute(select(db.events.c.id).order_by(db.events.c.id)).scalars().all()
        summary = c.execute(
            select(db.documents.c.invoice_count, db.documents.c.needs_review).where(doc)
        ).one()
    if path == "assistant":
        r = client.post(PROPOSALS + "/confirm", headers=headers, json=confirmation)
        assert r.status_code == 409
    else:
        r = client.post(f"{API}/documents/{doc_id}/reprocess", headers=headers)
        assert r.status_code == 409  # Do not acknowledge a retry the worker must refuse.
    with engine.connect() as c:
        assert c.scalar(select(db.documents.c.status).where(doc)) == "failed"
        assert c.execute(select(db.events.c.id).order_by(db.events.c.id)).scalars().all() == history_before
        assert (
            c.execute(select(db.documents.c.invoice_count, db.documents.c.needs_review).where(doc)).one()
            == summary
        )
        assert c.execute(select(db.invoices)).mappings().one() == before
        assert c.execute(select(db.revisions)).mappings().one() == revision
        assert c.execute(select(db.pages)).mappings().one() == page
