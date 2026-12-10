"""Worker lease and progress contracts on disposable databases and a one-row fictional bill."""

import hashlib
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from ledgerlens import db, operations, worker
from ledgerlens.settings import Settings
from sqlalchemy import event, func, insert, select, update

CSV = b"invoice_number,supplier_name,currency,total\nFABLE-1,Paper Moon,EUR,2.00\n"


@pytest.fixture
def workspace(auth_database, tmp_path, monkeypatch):
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "0")
    monkeypatch.setenv("LEDGERLENS_DISABLE_SEMANTIC", "1")
    cfg = Settings(auth_database, tmp_path / "uploads", tmp_path / "users", lease_seconds=9)
    engine = db.connect(cfg)
    try:
        db.initialize(engine)
        (cfg.storage / "fable.csv").write_bytes(CSV)
        with engine.begin() as c:
            c.execute(
                insert(db.documents).values(
                    id="fable",
                    filename="fable.csv",
                    format="csv",
                    bytes=len(CSV),
                    sha256=hashlib.sha256(CSV).hexdigest(),
                )
            )
        yield cfg, engine
    finally:
        engine.dispose()


class Clock:
    seconds = 100.0

    def time(self):
        return self.seconds

    monotonic = time


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(worker, "time", clock)
    monkeypatch.setattr(operations, "time", clock)
    return clock


def queue(cfg, engine, kind):
    if kind == "recheck":
        assert worker.run_one(cfg, engine)
        operations.enqueue(engine, "fable", "Check the fictional bill", "reviewer", None, "completed")
        return operations.runs
    if kind == "retry":
        with engine.begin() as c:
            c.execute(update(db.documents).values(status="failed", stage="failed"))
        operations.enqueue(engine, "fable", "Retry the fictional bill", "reviewer", None, "failed")
        return operations.runs
    return db.documents


@pytest.mark.parametrize("kind", ["document", "recheck"])
def test_expired_owner_cannot_renew_advance_or_finish_before_replacement(workspace, clock, kind):
    cfg, engine = workspace
    table = queue(cfg, engine, kind)
    first = worker.claim(cfg, engine)
    assert first
    with engine.connect() as c:
        before = c.execute(select(table)).mappings().one()
    clock.seconds = before["lease_until"]

    writes: list[dict[str, Any]] = [
        {},
        {"pages_done": 2},
        {"stage": "completed", "status": "completed"},
        {"status": "failed"},
    ]
    for values in writes:
        with pytest.raises(worker.LeaseLost), engine.begin() as c:
            worker.checkpoint(c, cfg, first, **values)
    with engine.connect() as c:
        assert c.execute(select(table)).mappings().one() == before
    next_attempt = worker.claim(cfg, engine)
    assert next_attempt and next_attempt["lease_id"] != first["lease_id"]


@pytest.mark.parametrize("kind", ["document", "recheck"])
def test_idle_checks_do_not_extend_the_four_attempt_recovery_budget(workspace, clock, kind):
    cfg, engine = workspace
    table = queue(cfg, engine, kind)
    for attempt in range(1, 5):
        job = worker.claim(cfg, engine)
        assert job
        deadline = clock.time() + cfg.lease_seconds
        clock.seconds = deadline - 1
        with engine.begin() as c:
            worker.checkpoint(c, cfg, job)  # Liveness alone isn't work.
            worker.checkpoint(c, cfg, job, lease_until=deadline + cfg.lease_seconds)
            worker.checkpoint(
                c, cfg, job, pages_done=0, stage="reading_source" if kind == "recheck" else "parsing"
            )
        with engine.connect() as c:
            assert c.execute(select(table.c.attempts, table.c.lease_until)).one() == (attempt, deadline)
        clock.seconds = deadline
    assert worker.claim(cfg, engine) is None
    with engine.connect() as c:
        assert c.execute(select(table.c.status, table.c.attempts, table.c.lease_id)).one() == (
            "failed",
            4,
            None,
        )
        if kind == "recheck":
            assert c.scalar(select(db.documents.c.status)) == "completed"
            assert c.scalar(select(db.invoices.c.version)) == 1
            assert not c.execute(select(operations.candidates)).first()


@pytest.mark.parametrize("kind", ["document", "recheck"])
def test_only_the_standalone_worker_can_fail_stop_in_a_stalled_parser(workspace, monkeypatch, kind):
    cfg, engine = workspace
    table = queue(cfg, engine, kind)
    # Exercise the real CLI in its *own* process. Shorten an already armed kernel timer at the parser
    # boundary; the finite wait also returns promptly if the CLI forgets to arm it. No hung child.
    probe = """
import runpy, signal
from threading import Event
from ledgerlens import parsing
original = parsing.iter_pages
def pause(*args, **kw):
    if signal.getitimer(signal.ITIMER_REAL)[0] > 0:
        print('parser timer armed', flush=True)
        signal.setitimer(signal.ITIMER_REAL, 0.02)
        Event().wait(0.5)
    yield from original(*args, **kw)
parsing.iter_pages = pause
runpy.run_module('ledgerlens.worker', run_name='__main__')
"""
    child = subprocess.run(
        [sys.executable, "-c", probe, "--once"],
        check=False,  # A signal exit is the expected outcome; only the child owns this timer.
        env={
            "PATH": os.defpath,
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "backend"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "DATABASE_URL": cfg.database,
            "LEDGERLENS_DATA": str(cfg.storage.parent),
            "LEDGERLENS_LLM_ENABLED": "0",
            "LEDGERLENS_DISABLE_SEMANTIC": "1",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert child.returncode == -signal.SIGALRM and "parser timer armed" in child.stdout
    with engine.begin() as c:
        assert c.scalar(select(table.c.status)) == "processing"
        c.execute(update(table).values(lease_until=0))  # Advance to restart, without sleeping.

    def unexpected(*args):
        pytest.fail("Embedded worker changed the caller's process timer")

    monkeypatch.setattr(signal, "setitimer", unexpected)
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(table.c.status, table.c.attempts)).one() == ("completed", 2)


@pytest.mark.parametrize("seconds", [0, -1, float("nan"), float("inf")])
def test_nonpositive_or_unbounded_lease_cannot_claim_a_document(workspace, seconds):
    from dataclasses import replace

    cfg, engine = workspace
    with pytest.raises(ValueError, match="lease_seconds"):
        worker.claim(replace(cfg, lease_seconds=seconds), engine)
    with engine.connect() as c:
        assert c.execute(select(db.documents.c.status, db.documents.c.attempts)).one() == ("queued", 0)


@pytest.mark.parametrize("kind", ["document", "recheck"])
def test_work_on_successive_records_can_outlast_a_single_lease(workspace, clock, monkeypatch, kind):
    from ledgerlens import finance

    cfg, engine = workspace
    source = CSV + b"FABLE-2,Paper Moon,EUR,3.00\nFABLE-3,Paper Moon,EUR,4.00\n"
    (cfg.storage / "fable.csv").write_bytes(source)
    with engine.begin() as c:
        c.execute(update(db.documents).values(bytes=len(source), sha256=hashlib.sha256(source).hexdigest()))
    table = queue(cfg, engine, kind)
    extract = finance.extract_invoices

    def slow_records(pages):
        for item in extract(pages):
            clock.seconds += 4
            yield item

    monkeypatch.setattr(finance, "extract_invoices", slow_records)
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(table.c.status, table.c.attempts, table.c.invoice_count)).one() == (
            "completed",
            1,
            3,
        )


@pytest.mark.parametrize("output", [db.pages, db.invoices, operations.candidates], ids=lambda t: t.name)
def test_expiry_during_output_write_rolls_back_the_entire_batch(workspace, clock, output):
    cfg, engine = workspace
    recheck = output is operations.candidates
    table = queue(cfg, engine, "recheck" if recheck else "document")

    def late_insert(conn, cursor, statement, parameters, ctx, many):
        if ctx.isinsert and ctx.compiled.statement.table.name == output.name:
            clock.seconds += cfg.lease_seconds

    event.listen(engine, "after_cursor_execute", late_insert)
    try:
        assert worker.run_one(cfg, engine)
    finally:
        event.remove(engine, "after_cursor_execute", late_insert)
    with engine.connect() as c:
        assert c.scalar(select(table.c.status)) == "processing"
        assert c.scalar(select(func.count()).select_from(output)) == 0
        assert c.scalar(select(table.c.pages_done)) == (0 if output is db.pages else 1)
        assert c.scalar(select(db.documents.c.status)) == ("completed" if recheck else "processing")
        assert not c.scalar(
            select(db.events.c.id).where(
                db.events.c.stage == ("recheck_completed" if recheck else "completed")
            )
        )
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(table.c.status, table.c.attempts, table.c.invoice_count)).one() == (
            "completed",
            2,
            1,
        )
        assert c.scalar(select(func.count()).select_from(output)) == 1


@pytest.mark.parametrize("kind", ["document", "retry", "recheck"])
def test_live_stage_matches_extraction_then_validation(workspace, monkeypatch, kind):
    from ledgerlens import finance

    cfg, engine = workspace
    queue(cfg, engine, kind)
    extract, validate = finance.extract_invoices, finance.validate
    seen = []

    def snapshot():
        (job,) = operations.matrix(engine)["active_jobs"]
        return job["kind"], job["stage"], job["timeline"][-1]["stage"]

    def extracting(pages):
        yield from extract(pages)
        seen.append(("extract", *snapshot()))  # The lazy extractor is only now exhausted.

    def validating(fields, lines):
        seen.append(("validate", *snapshot()))
        return validate(fields, lines)

    monkeypatch.setattr(finance, "extract_invoices", extracting)
    monkeypatch.setattr(finance, "validate", validating)
    assert worker.run_one(cfg, engine)
    assert seen == [
        ("extract", kind, "reading_source", "recheck_started")
        if kind == "recheck"
        else ("extract", kind, "extracting", "extracting"),
        ("validate", kind, "validating", "validating"),
    ]


def test_no_invoices_means_review_not_a_fictitious_validation_pass(workspace):
    cfg, engine = workspace
    source = b"color,name\nblue,moon\n"
    (cfg.storage / "fable.csv").write_bytes(source)
    with engine.begin() as c:
        c.execute(update(db.documents).values(bytes=len(source), sha256=hashlib.sha256(source).hexdigest()))
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(db.documents.c.status, db.documents.c.needs_review)).one() == (
            "completed",
            True,
        )
        assert "validating" not in c.scalars(select(db.events.c.stage)).all()


@pytest.mark.parametrize("kind", ["retry", "recheck"])
def test_expired_failure_is_not_published_to_history_or_run(workspace, clock, monkeypatch, kind):
    from ledgerlens import finance

    cfg, engine = workspace
    table = queue(cfg, engine, kind)
    stage = "recheck_failed" if kind == "recheck" else "failed"
    record = worker.record

    def slow_audit(c, ident, event_stage, message):
        record(c, ident, event_stage, message)
        if event_stage == stage:
            clock.seconds += cfg.lease_seconds

    def unavailable(*args):
        raise ValueError("Simulated validation failure")

    monkeypatch.setattr(worker, "record", slow_audit)
    monkeypatch.setattr(finance, "validate", unavailable)
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(table.c.stage, table.c.status)).one() == ("validating", "processing")
        assert not c.scalar(select(db.events.c.id).where(db.events.c.stage == stage))


def test_validation_transition_and_retry_mirror_roll_back_if_audit_stalls(workspace, clock, monkeypatch):
    cfg, engine = workspace
    queue(cfg, engine, "retry")
    record = worker.record

    def slow_stage(c, ident, stage, message):
        record(c, ident, stage, message)
        if stage == "validating":
            clock.seconds += cfg.lease_seconds

    monkeypatch.setattr(worker, "record", slow_stage)
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        for t in (db.documents, operations.runs):
            assert c.scalar(select(t.c.stage)) == "extracting"
        assert "validating" not in c.scalars(select(db.events.c.stage)).all()


def test_recheck_cannot_count_the_same_source_page_as_new_work(workspace, monkeypatch):
    from ledgerlens import parsing

    cfg, engine = workspace
    queue(cfg, engine, "recheck")
    parse = parsing.iter_pages

    def repeated_page(*args):
        for page in parse(*args):
            yield page
            yield page

    monkeypatch.setattr(parsing, "iter_pages", repeated_page)
    assert worker.run_one(cfg, engine)
    with engine.connect() as c:
        assert c.execute(select(operations.runs.c.status, operations.runs.c.pages_done)).one() == (
            "failed",
            1,
        )
        assert not c.scalar(select(operations.candidates.c.number))
        assert c.scalar(select(db.documents.c.status)) == "completed"


@pytest.mark.skipif(os.getenv("LEDGERLENS_ISOLATED_PG") != "1", reason="requires independent row locks")
@pytest.mark.parametrize("held", [db.documents, operations.runs], ids=["lease-row", "retry-mirror"])
def test_lock_wait_cannot_publish_a_retry_using_pre_wait_time(workspace, clock, held):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue

    from test_review_integrity import wait_for_contention

    cfg, engine = workspace
    queue(cfg, engine, "retry")
    job = worker.claim(cfg, engine)
    assert job
    pid = Queue()

    def finish():
        with engine.begin() as c:
            c.exec_driver_sql("SET LOCAL statement_timeout = '10s'")
            pid.put(c.scalar(select(func.pg_backend_pid())))
            worker.checkpoint(c, cfg, job, stage="completed", status="completed")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as holder:
            holder.execute(select(held.c.id).with_for_update())
            attempt = pool.submit(finish)
            wait_for_contention(holder, pid.get(timeout=5), attempt)
            clock.seconds = job["lease_until"]
        with pytest.raises(worker.LeaseLost):
            attempt.result(timeout=10)
    with engine.connect() as c:
        for t in (db.documents, operations.runs):
            assert c.execute(select(t.c.status, t.c.stage)).one() == ("processing", "parsing")
