"""Restartable SQL-backed OCR worker. Run separately from the API, with one parser thread per process."""

import argparse
import inspect
import logging
import math
import signal
import threading
import time

from sqlalchemy import and_, func, insert, or_, select, update

from . import operations  # Register run metadata before initialize(), including worker-only startup.
from .db import connect, documents, initialize, invoices, pages, record, stamp, uid
from .review import identity, lock_identities, refresh_duplicates
from .settings import Settings
from .storage import storage_path

log = logging.getLogger("ledgerlens.worker")


class LeaseLost(Exception):
    pass


def eligible(now):
    return or_(
        documents.c.status == "queued",
        and_(documents.c.status == "processing", documents.c.lease_until <= now),
    )


def claim(cfg, engine):
    if not math.isfinite(cfg.lease_seconds) or cfg.lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive and finite")
    with engine.begin() as c:
        if engine.dialect.name == "sqlite":
            c.exec_driver_sql("BEGIN IMMEDIATE")
        now = time.time()
        q = select(documents).where(eligible(now)).order_by(documents.c.created_at, documents.c.id).limit(1)
        if engine.dialect.name == "postgresql":
            q = q.with_for_update(skip_locked=True)
        row = c.execute(q).mappings().first()
        if job := operations.claim_recheck(c, cfg, now, row["created_at"] if row else None):
            return job
        if row is None:
            return None
        if row["status"] == "processing" and row["attempts"] >= 4:
            c.execute(
                update(documents)
                .where(documents.c.id == row["id"])
                .values(
                    status="failed",
                    stage="failed",
                    lease_id=None,
                    lease_until=None,
                    error="Workers repeatedly lost their lease. Inspect worker health before retrying.",
                )
            )
            record(c, row["id"], "failed", "Worker lease recovery budget exhausted.")
            operations.observe_retry(
                c, row["id"], status="failed", stage="failed", error="Worker lease recovery budget exhausted."
            )
            return None
        values = {
            "status": "processing",
            "stage": "parsing",
            "lease_id": uid(),
            "lease_until": now + cfg.lease_seconds,
            "attempts": row["attempts"] + 1,
            "error": None,
        }
        result = c.execute(
            update(documents).where(documents.c.id == row["id"], eligible(now)).values(**values)
        )
        if result.rowcount != 1:
            return None
        record(c, row["id"], "parsing", "Worker started; previously committed pages can be reused.")
        operations.observe_retry(c, row["id"], **values)
        return {**row, **values}


def checkpoint(c, cfg, doc, *, work_done=False, **values):
    """Fence all writes, including terminal ones. Return True only for an actual renewal."""
    recheck = "run_id" in doc
    table, pk = (operations.runs, doc["run_id"]) if recheck else (documents, doc["id"])
    owned = and_(table.c.id == pk, table.c.status == "processing", table.c.lease_id == doc["lease_id"])
    # Sample time *after* obtaining the lock, not before a possibly long writer wait.
    if c.dialect.name == "sqlite" and not c.connection.driver_connection.in_transaction:
        c.exec_driver_sql("BEGIN IMMEDIATE")
    row = c.execute(
        select(table.c.lease_until, table.c.stage, table.c.pages_done)
        .where(owned)
        .with_for_update(key_share=True)
    ).one_or_none()
    now = time.time()
    if row is None or row.lease_until is None or row.lease_until <= now:
        raise LeaseLost()
    # Lease ownership and expiry are derived here, never taken from progress payloads.
    values.pop("lease_id", None)
    values.pop("lease_until", None)
    stage_changed = "stage" in values and values["stage"] != row.stage
    if recheck and stage_changed:
        values["stage_at"] = stamp()
    if values.get("status") in ("completed", "failed"):
        values.update(lease_id=None, lease_until=None)
        if recheck:
            values["finished_at"] = stamp()
    elif work_done or stage_changed or values.get("pages_done", row.pages_done) > row.pages_done:
        values["lease_until"] = now + cfg.lease_seconds
    if values:
        c.execute(update(table).where(owned).values(**values))
        if not recheck:
            operations.observe_retry(c, doc["id"], **values)
        # The retry mirror itself can block on another writer. Both changes must roll back if the
        # lease we entered with expired while writing; the proposed renewal is not yet committed.
        if time.time() >= row.lease_until:
            raise LeaseLost()
    return values.get("lease_until") is not None


class AttemptProgress:
    """Renew from the processing thread, never independently of completed work units."""

    def __init__(self, cfg, engine, doc, watchdog):
        self.cfg, self.engine, self.doc = cfg, engine, doc
        self.watchdog = watchdog
        self.renewed()

    def renewed(self):
        self.next_check = time.monotonic() + self.cfg.lease_seconds / 3
        if self.watchdog is not None:
            self.watchdog(self.cfg.lease_seconds)

    def checkpoint(self, c, **values):
        if checkpoint(c, self.cfg, self.doc, **values):
            self.renewed()

    def unit_completed(self):
        # Fast pages/records don't incur a DB round trip each. This never invents a public count.
        if time.monotonic() >= self.next_check:
            with self.engine.begin() as c:
                self.checkpoint(c, work_done=True)


def _page_input(engine, doc_id, progress):
    # Release DB cursors before any provider call. Stable keyset pagination bounds the working set.
    after = 0
    while True:
        with engine.connect() as c:
            q = (
                select(pages.c.number, pages.c.label, pages.c.text, pages.c.method, pages.c.details)
                .where(pages.c.document_id == doc_id, pages.c.number > after)
                .order_by(pages.c.number)
                .limit(16)
            )
            rows = c.execute(q).mappings().all()
        if not rows:
            return
        for r in rows:
            after = r["number"]
            yield {
                "number": r["number"],
                "label": r["label"],
                "text": r["text"],
                "method": r["method"],
                **r["details"],
            }
            progress.unit_completed()


def _process(cfg, engine, doc, progress):
    from .finance import extract_invoices, validate
    from .parsing import ParseError, iter_pages
    from .retrieval import embed

    ident = doc["id"]
    path = storage_path(cfg, doc)
    with engine.connect() as c:
        # Covers older requeue paths too. A document with published results needs a separate recheck,
        # never another authoritative extraction; don't even append pages or recompute duplicate flags.
        if c.scalar(select(invoices.c.id).where(invoices.c.document_id == ident).limit(1)) is not None:
            raise ParseError("This document already has invoice records; operator review is required.")
        last = c.execute(select(func.max(pages.c.number)).where(pages.c.document_id == ident)).scalar() or 0
    options = (
        {"start_number": last + 1}
        if last and "start_number" in inspect.signature(iter_pages).parameters
        else {}
    )
    batch = []

    def persist():
        if batch:
            with engine.begin() as c:
                progress.checkpoint(c)  # Pin the owner; a late insert must roll back, not advance progress.
                c.execute(insert(pages), batch)
                progress.checkpoint(c, pages_done=batch[-1]["number"])
            batch.clear()

    try:
        for pg in iter_pages(path, doc["format"], **options):
            n = pg["number"]
            if n <= last:
                continue
            if n != last + 1:
                raise ValueError("Parser returned non-sequential pages.")
            details = {k: pg[k] for k in ("rows", "sheet", "row_start", "warnings") if k in pg}
            batch.append(
                {
                    "id": uid(),
                    "document_id": ident,
                    "number": n,
                    "label": pg["label"][:300],
                    "method": pg["method"],
                    "text": pg["text"],
                    "details": details,
                    "embedding": embed(pg["text"]) if pg["text"].strip() else None,
                }
            )
            last = n
            if len(batch) >= 10 or pg["method"] == "ocr" or n == 1:
                persist()
            else:
                progress.unit_completed()
        persist()
    finally:
        batch.clear()
    if last == 0:
        raise ValueError("No pages parsed.")
    with engine.begin() as c:
        progress.checkpoint(c)
        record(
            c,
            ident,
            "extracting",
            f"Parsed {last} source page(s) or sheet blocks; extracting grounded fields.",
        )
        progress.checkpoint(c, stage="extracting", pages_done=last)
    extracted = []
    for item in extract_invoices(_page_input(engine, ident, progress)):
        if len(extracted) >= 5000:
            raise ValueError("The file exceeds the 5,000-record limit.")
        f = item["fields"]
        extracted.append(
            {
                "id": uid(),
                "document_id": ident,
                "fields": f,
                "original_fields": f,
                "issues": item.get("issues") or [],
                "identity": identity(f),
                "line_items": item["line_items"],
                "evidence": item["evidence"],
                "method": item["method"],
                "first_page": item["first_page"],
                "last_page": item["last_page"],
            }
        )
        progress.unit_completed()
    if extracted:
        with engine.begin() as c:
            progress.checkpoint(c)
            record(c, ident, "validating", "Checking required fields, line items and financial totals.")
            progress.checkpoint(c, stage="validating")
        for row in extracted:
            issues = list(validate(row["fields"], row["line_items"]))
            issues.extend(
                x
                for x in row["issues"]
                if isinstance(x, dict) and {"code", "field", "message"} <= x.keys() and x not in issues
            )
            row["issues"] = issues
            progress.unit_completed()
    with engine.begin() as c:
        keys = {r["identity"] for r in extracted}
        lock_identities(c, keys)
        progress.checkpoint(c, needs_review=not extracted or any(x["issues"] for x in extracted))
        if extracted:
            c.execute(insert(invoices), extracted)
        refresh_duplicates(c, keys)
        record(
            c, ident, "completed", f"{len(extracted)} invoice record(s) available. No payment was submitted."
        )
        progress.checkpoint(c, status="completed", stage="completed", invoice_count=len(extracted))


def run_one(cfg, engine, *, watchdog=None):
    doc = claim(cfg, engine)
    if not doc:
        return False

    try:
        progress = AttemptProgress(cfg, engine, doc, watchdog)
        if "run_id" in doc:
            operations.process_recheck(cfg, engine, doc, progress)
        else:
            _process(cfg, engine, doc, progress)
    except LeaseLost:
        log.warning("Lease expired or superseded for %s", doc["id"])
    except Exception as exc:  # noqa: BLE001 -- isolate job failures without leaking provider/SQL details.
        from .parsing import ParseError

        # Only documented parser messages may reach an operator; never surface SQL, file paths or provider payloads.
        reason = (
            str(exc)[:300]
            if isinstance(exc, ParseError)
            else "Processing could not complete; check file quality, model settings and worker logs."
        )
        log.warning("Document %s failed: %s", doc["id"], type(exc).__name__)
        try:
            with engine.begin() as c:
                checkpoint(c, cfg, doc)
                record(c, doc["id"], "recheck_failed" if "run_id" in doc else "failed", reason)
                checkpoint(c, cfg, doc, status="failed", stage="failed", error=reason)
        except LeaseLost:
            pass
    finally:
        if watchdog is not None:
            watchdog(0)
    return True


def main(*, watchdog=None):
    p = argparse.ArgumentParser(description="LedgerLens background document worker")
    p.add_argument("--once", action="store_true", help="Try to claim and run one job, then exit.")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO)
    cfg = Settings.from_env()
    engine = connect(cfg)
    initialize(engine)
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    try:
        while not done.is_set():
            busy = run_one(cfg, engine, watchdog=watchdog)
            if args.once:
                break
            if not busy:
                done.wait(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    # CLI process only. The kernel's default action works even inside stuck native code. The service
    # supervisor can restart the single worker; embedded callers never install a process timer.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
    main(watchdog=lambda seconds: signal.setitimer(signal.ITIMER_REAL, seconds))
