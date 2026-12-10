"""Review writes against disposable SQLite or the guarded, socket-only PostgreSQL fixture.

Run the PostgreSQL cases without changing the auth harness:
PYTEST_ADDOPTS='tests/test_review_integrity.py -k review_integrity' bash scripts/check_postgres_auth.sh
"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from queue import Queue
from time import monotonic, sleep

import pytest
from ledgerlens.db import connect, documents, events, initialize, invoices, revisions
from ledgerlens.finance import extract_invoices, validate
from ledgerlens.review import (
    DUPLICATE,
    ReviewConflict,
    change,
    identity,
    lock_identities,
    refresh_duplicates,
    refresh_review,
)
from ledgerlens.settings import Settings
from ledgerlens.worker import run_one
from sqlalchemy import func, insert, select, update


@pytest.fixture
def cfg(auth_database, tmp_path):
    return Settings(auth_database, tmp_path / "blobs", tmp_path / "users")


@pytest.fixture
def db(cfg):
    engine = connect(cfg)
    try:
        initialize(engine)
        yield engine
    finally:
        engine.dispose()


def reading(number, *, total="11.00", extra=""):
    text = (
        f"Invoice No: {number}\nInvoice date: 2025-03-01\nSupplier: Paper Ltd\nCustomer: East Library\n"
        f"Subtotal: USD 10.00\nTax: USD 1.00\nTotal due: USD {total}\n{extra}"
    )
    (item,) = extract_invoices(
        [{"number": 1, "method": "native", "label": "Page 1", "text": text}], provider=None
    )
    return item


def seed_document(c, doc_id, records):
    # Mirror the worker's published JSON, including legacy findings with no provenance tag.
    rows = [
        {
            **item,
            "id": invoice_id,
            "document_id": doc_id,
            "original_fields": item["fields"],
            "identity": identity(item["fields"]),
            "issues": [*validate(item["fields"], item["line_items"]), *item["issues"]],
        }
        for invoice_id, item in records.items()
    ]
    c.execute(
        insert(documents).values(
            id=doc_id,
            filename="synthetic.pdf",
            format="pdf",
            sha256=sha256(doc_id.encode()).hexdigest(),
            bytes=1,
            status="completed",
            invoice_count=len(rows),
            needs_review=not rows or any(r["issues"] for r in rows),
        )
    )
    if rows:
        c.execute(insert(invoices), rows)


def test_correction_keeps_worker_warning_not_resolved_validation_or_duplicate(db, cfg, monkeypatch):
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "0")
    monkeypatch.setenv("LEDGERLENS_DISABLE_SEMANTIC", "1")
    source = (
        b"Invoice No,P-1\nInvoice date,2025-03-01\nSupplier,Paper Ltd\nCustomer,East Library\n"
        b"Subtotal,USD 10.00\nTax,USD 1.00\nTotal due,USD 12.00\nDue date,2025-03-10\nDue date,2025-03-11\n"
    )
    (cfg.storage / "upload.csv").write_bytes(source)
    with db.begin() as c:
        seed_document(c, "peer", {"match": reading("P-1")})
        c.execute(
            insert(documents).values(
                id="upload",
                filename="source.csv",
                format="csv",
                bytes=len(source),
                sha256=sha256(source).hexdigest(),
            )
        )
    assert run_one(cfg, db)
    with db.begin() as c:
        item = c.execute(select(invoices).where(invoices.c.document_id == "upload")).mappings().one()
        assert [i["code"] for i in item["issues"]] == ["total_mismatch", "ambiguous_field", DUPLICATE]
        warning = item["issues"][1]
        saved = change(
            c, item["id"], 1, {"total": "11.00", "invoice_number": "P-3"}, "Checked source", "editor"
        )
    with db.connect() as c:
        issues = dict(c.execute(select(invoices.c.id, invoices.c.issues)).all())
        assert saved["issues"] == issues[item["id"]] == [warning] and issues["match"] == []
        assert dict(c.execute(select(documents.c.id, documents.c.needs_review)).all()) == {
            "upload": True,
            "peer": False,
        }
    assert saved["original_fields"] == item["fields"] and saved["evidence"] == item["evidence"]
    assert saved["history"][0]["before"] == {"total": "12.00", "invoice_number": "P-1"}


@pytest.mark.parametrize("status,expected", [("completed", True), ("queued", False)])
def test_empty_document_needs_review_only_once_completed(db, status, expected):
    with db.begin() as c:
        seed_document(c, "empty", {})
        c.execute(update(documents).values(status=status, needs_review=not expected))
        refresh_review(c, "empty")
    with db.connect() as c:
        assert c.scalar(select(documents.c.needs_review)) is expected


def concurrent_change(db, started, invoice_id, version, changes):
    with db.begin() as c:
        if c.dialect.name == "postgresql":
            c.exec_driver_sql("SET LOCAL statement_timeout = '10s'")
            started.put(c.scalar(select(func.pg_backend_pid())))
        else:
            started.put(None)
        return change(c, invoice_id, version, changes, "Compared with the source", "second")


def wait_for_contention(holder, waiter_pid, edit):
    # SQLite already serializes writers. On PostgreSQL, commit the holder only
    # once the peer editor is *actually waiting*, not after an estimated delay.
    if waiter_pid is None:
        return
    holder_pid = holder.scalar(select(func.pg_backend_pid()))
    deadline = monotonic() + 5
    while monotonic() < deadline:
        if holder_pid in holder.scalar(select(func.pg_blocking_pids(waiter_pid))):
            return
        if edit.done():
            edit.result()
            pytest.fail("The competing edit committed before the holder")
        sleep(0.01)
    pytest.fail("The competing edit did not wait for the holder")


def test_competing_invoice_revision_cannot_erase_warning_or_append_audit(db):
    item = reading("P-1", total="12.00", extra="Due date: 2025-03-10\nDue date: 2025-03-11")
    # Legacy source findings need not be known to the current extractor; keep their full JSON.
    item["issues"].append({"code": "source_note", "field": "page", "message": "Check imprint", "page": 1})
    with db.begin() as c:
        seed_document(c, "doc", {"invoice": item})

    started = Queue()
    with ThreadPoolExecutor(1) as pool:
        with db.begin() as holder:
            change(holder, "invoice", 1, {"total": "11.00"}, "Checked the sum", "first")
            edit = pool.submit(concurrent_change, db, started, "invoice", 1, {"tax": "2.00"})
            wait_for_contention(holder, started.get(timeout=5), edit)
        with pytest.raises(ReviewConflict):
            edit.result(timeout=10)

    with db.connect() as c:
        row = c.execute(select(invoices)).mappings().one()
        assert row["fields"] == {**item["fields"], "total": "11.00"}
        assert row["version"] == 2 and row["issues"] == item["issues"]
        assert c.scalar(select(documents.c.needs_review)) is True
        assert c.execute(select(revisions.c.actor, revisions.c.version)).one() == ("first", 2)
        assert c.scalars(select(events.c.stage)).all() == ["corrected"]


@pytest.mark.parametrize("before,after,flag", [("11.00", "12.00", True), ("12.00", "11.00", False)])
def test_concurrent_duplicate_removal_sees_committed_sibling_edit(db, before, after, flag):
    with db.begin() as c:
        seed_document(c, "peer", {"match": reading("P-1"), "sibling": reading("P-2", total=before)})
        seed_document(c, "edited", {"moving": reading("P-3")})
        joined = change(c, "moving", 1, {"invoice_number": "P-1"}, "Matched source number", "first")
        assert [i["code"] for i in joined["issues"]] == [DUPLICATE]

    started = Queue()

    with ThreadPoolExecutor(1) as pool:
        with db.begin() as holder:
            change(holder, "sibling", 1, {"total": after}, "Checked the printed total", "first")
            edit = pool.submit(concurrent_change, db, started, "moving", 2, {"invoice_number": "P-3"})
            wait_for_contention(holder, started.get(timeout=5), edit)
        assert edit.result(timeout=10)["issues"] == []

    with db.connect() as c:
        issues = dict(c.execute(select(invoices.c.id, invoices.c.issues)).tuples().all())
        assert issues["match"] == issues["moving"] == []
        assert [i["code"] for i in issues["sibling"]] == (["total_mismatch"] if flag else [])
        assert dict(c.execute(select(documents.c.id, documents.c.needs_review)).tuples().all()) == {
            "peer": flag,
            "edited": False,
        }


def test_losing_two_identities_locks_edited_and_peer_documents_in_one_order(db):
    with db.begin() as c:
        first, second = reading("P-1"), reading("P-2")
        keys = {identity(first["fields"]), identity(second["fields"])}
        lock_identities(c, keys)
        seed_document(c, "a", {"a1": first, "a2": second})
        seed_document(c, "b", {"b1": first, "b2": second})
        refresh_duplicates(c, keys)

    started = Queue()
    clear_number = {"invoice_number": None}
    with ThreadPoolExecutor(1) as pool:
        with db.begin() as holder:
            if holder.dialect.name == "postgresql":
                holder.exec_driver_sql("SET LOCAL statement_timeout = '10s'")
                # Pin 'a' so the competing edit cannot acquire both documents at once.
                holder.execute(select(documents.c.id).where(documents.c.id == "a").with_for_update())
            else:
                holder.exec_driver_sql("BEGIN IMMEDIATE")
            edit = pool.submit(concurrent_change, db, started, "a1", 1, clear_number)
            wait_for_contention(holder, started.get(timeout=5), edit)
            change(holder, "b2", 1, clear_number, "No printed number", "first")
        edit.result(timeout=10)

    with db.connect() as c:
        assert {
            k: [x["code"] for x in v] for k, v in c.execute(select(invoices.c.id, invoices.c.issues))
        } == {
            "a1": ["missing_field"],
            "b1": [],
            "a2": [],
            "b2": ["missing_field"],
        }
        assert c.scalars(select(documents.c.needs_review)).all() == [True, True]
