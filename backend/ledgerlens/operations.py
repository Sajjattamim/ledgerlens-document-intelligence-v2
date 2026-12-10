"""Audited retries and read-only second readings of immutable source documents."""

import hashlib
import json
import time
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
    and_,
    case,
    func,
    insert,
    or_,
    select,
    update,
)

from . import db
from .review import compare_fields, identity, normalized
from .sessions import PRIVATE
from .storage import FORMATS, storage_path

ACTIVE = ("queued", "processing")
STATUSES = (*ACTIVE, "completed", "failed")
JOB_LIMIT = 12
runs = Table(
    "processing_runs",
    db.meta,
    db.ident(),
    db.doc_ref(),
    Column("kind", String(12), nullable=False),
    Column("status", String(16), nullable=False),
    Column("stage", String(32), nullable=False),
    Column("actor", String(100), nullable=False),
    Column("reason", String(400), nullable=False),
    Column("request_key", String(36)),
    Column("created_at", String(32), nullable=False, default=db.stamp),
    Column("started_at", String(32)),
    Column("stage_at", String(32)),
    Column("finished_at", String(32)),
    Column("attempts", Integer, nullable=False, default=0),
    Column("lease_id", String(36)),
    Column("lease_until", Float),
    Column("pages_done", Integer, nullable=False, default=0),
    Column("invoice_count", Integer),
    Column("unmatched_current", Integer),
    Column("error", String(400)),
    UniqueConstraint("document_id", "actor", "request_key"),
)
_active = runs.c.status.in_(ACTIVE)
Index(
    "uq_processing_run_active",
    runs.c.document_id,
    unique=True,
    sqlite_where=_active,
    postgresql_where=_active,
)
Index("ix_processing_run_history", runs.c.document_id, runs.c.created_at, runs.c.id)
Index("ix_processing_run_claim", runs.c.kind, runs.c.status, runs.c.created_at)
candidates = Table(
    "processing_candidates",
    db.meta,
    Column("run_id", String(36), ForeignKey("processing_runs.id", ondelete="CASCADE"), primary_key=True),
    Column("number", Integer, primary_key=True),
    Column("entry", JSON, nullable=False),
)
RUN_FIELDS = (
    "id",
    "document_id",
    "kind",
    "status",
    "stage",
    "actor",
    "reason",
    "created_at",
    "started_at",
    "finished_at",
    "attempts",
    "pages_done",
    "invoice_count",
    "unmatched_current",
    "error",
)


class Resubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: str = Field(min_length=3, max_length=400)

    @field_validator("reason")
    @classmethod
    def reason_text(cls, value):
        reason = value.strip()
        if len(reason) < 3 or not reason.isprintable():
            raise ValueError("Give a readable, single-line reason (3–400 characters).")
        return reason


def _receipt(row):
    return {
        "document_id": row["document_id"],
        "kind": row["kind"],
        "status": row["status"],
        "run_id": row["id"],
    }


def _document(c, document_id, *, lock=False):
    q = select(db.documents).where(db.documents.c.id == document_id)
    row = c.execute(q.with_for_update() if lock else q).mappings().first()
    if row is None:
        raise HTTPException(404, "Document not found.")
    return row


def enqueue(engine, document_id, reason, who, key, expected_status):
    with engine.begin() as c:
        if c.dialect.name == "sqlite":
            c.exec_driver_sql("BEGIN IMMEDIATE")
        doc = _document(c, document_id, lock=True)
        if key:
            prior = (
                c.execute(
                    select(runs).where(
                        runs.c.document_id == document_id, runs.c.actor == who, runs.c.request_key == key
                    )
                )
                .mappings()
                .first()
            )
            if prior:
                if prior["reason"] != reason:
                    raise HTTPException(409, "This request key was already used for a different reason.")
                return _receipt(prior)
        if expected_status and doc["status"] != expected_status:
            raise HTTPException(409, "Document status changed. Review it before resubmitting.")
        if (
            doc["status"] not in ("failed", "completed")
            or c.execute(select(runs.c.id).where(runs.c.document_id == document_id, _active)).first()
        ):
            raise HTTPException(
                409, "Processing is already pending. Check the current run before resubmitting."
            )
        kind = "retry" if doc["status"] == "failed" else "recheck"
        values = {
            "id": db.uid(),
            "document_id": document_id,
            "kind": kind,
            "reason": reason,
            "actor": who,
            "status": "queued",
            "stage": "queued",
            "request_key": key,
            "pages_done": 0,
        }
        if kind == "retry":
            if c.execute(
                select(db.invoices.c.id).where(db.invoices.c.document_id == document_id).limit(1)
            ).first():
                raise HTTPException(
                    409, "This failed document already has invoice records; operator review is required."
                )
            saved = c.execute(
                select(func.count()).select_from(db.pages).where(db.pages.c.document_id == document_id)
            ).scalar_one()
            values["pages_done"] = saved
            c.execute(
                update(db.documents)
                .where(db.documents.c.id == document_id)
                .values(
                    status="queued",
                    stage="queued",
                    pages_done=saved,
                    attempts=0,
                    lease_id=None,
                    lease_until=None,
                    error=None,
                )
            )
        c.execute(insert(runs).values(**values))
        db.record(
            c,
            document_id,
            "queued" if kind == "retry" else "recheck_queued",
            "Reviewer requested a retry."
            if kind == "retry"
            else "Separate candidate reading requested; current records unchanged.",
        )
        return _receipt(values)


def observe_retry(c, doc_id, **values):
    """Mirror only a manual retry, in the *same fenced transaction* as its document."""
    changes = {
        k: v
        for k, v in values.items()
        if k in ("stage", "status", "error", "pages_done", "invoice_count", "attempts")
    }
    if not changes:  # Lease renewal isn't a new processing stage.
        return
    if changes.get("status") == "processing":
        changes["started_at"] = func.coalesce(runs.c.started_at, db.stamp())
    elif changes.get("status") in ("failed", "completed"):
        changes["finished_at"] = db.stamp()
    c.execute(
        update(runs).where(runs.c.document_id == doc_id, runs.c.kind == "retry", _active).values(**changes)
    )


def claim_recheck(c, cfg, now, not_after):
    """Run the older of the two queues. Called inside the document claim transaction."""
    q = select(runs).where(
        runs.c.kind == "recheck",
        or_(runs.c.status == "queued", and_(runs.c.status == "processing", runs.c.lease_until <= now)),
    )
    if not_after is not None:
        q = q.where(runs.c.created_at <= not_after)
    q = q.order_by(runs.c.created_at, runs.c.id).limit(1)
    if c.dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    run = c.execute(q).mappings().first()
    if run is None:
        return None
    if run["attempts"] >= 4:
        reason = "Candidate worker lease recovery budget exhausted. Current records are unchanged."
        c.execute(
            update(runs)
            .where(runs.c.id == run["id"])
            .values(
                status="failed",
                stage="failed",
                error=reason,
                finished_at=db.stamp(),
                lease_id=None,
                lease_until=None,
            )
        )
        db.record(c, run["document_id"], "recheck_failed", reason)
        return None
    token = db.uid()
    c.execute(
        update(runs)
        .where(runs.c.id == run["id"])
        .values(
            status="processing",
            stage="reading_source",
            pages_done=0,
            attempts=run["attempts"] + 1,
            started_at=run["started_at"] or db.stamp(),
            lease_id=token,
            lease_until=now + cfg.lease_seconds,
        )
    )
    doc = _document(c, run["document_id"])
    db.record(
        c, doc["id"], "recheck_started", "Worker is rereading the stored source for a separate candidate."
    )
    return {**doc, "run_id": run["id"], "lease_id": token}


def _match_candidates(current, readings):
    # Match to the original machine identity, not a potentially corrected invoice number.
    def span(r):
        return r["first_page"], r["last_page"]

    by_key, by_span = defaultdict(list), defaultdict(list)
    for inv in current:
        by_key[identity(inv["original_fields"])].append(inv)
        by_span[span(inv)].append(inv)
    keys = Counter(identity(r["fields"]) for r in readings)
    spans = Counter(span(r) for r in readings)

    for reading in readings:
        fields = reading["fields"]
        key = identity(fields)
        match = None
        if key and keys[key] == 1 and len(by_key[key]) == 1:
            match = by_key[key][0]
        elif spans[span(reading)] == 1 and len(by_span[span(reading)]) == 1:
            inv = by_span[span(reading)][0]
            original = inv["original_fields"]
            # Never pair by position when IDs conflict or a business key could match elsewhere.
            if not (key and by_key[key] or keys[identity(original)] and identity(original)) and all(
                not fields.get(k) or not original.get(k) or normalized(fields[k]) == normalized(original[k])
                for k in ("invoice_number", "supplier_name", "currency")
            ):
                match = inv
        diffs = []
        if match is not None:
            diffs = [
                {"field": r["field"], "current": r["left"], "candidate": r["right"]}
                for r in compare_fields(match["fields"], fields)["rows"]
                if r["status"] != "match" and r["left"] != r["right"]
            ]
        yield {
            "candidate": reading,
            "current_invoice_id": match["id"] if match else None,
            "current_version": match["version"] if match else None,
            "differences": diffs,
        }


def process_recheck(cfg, engine, job, progress):
    """No writes to authoritative pages, invoice fields, flags, revisions or reconciliations."""
    from .finance import extract_invoices, validate
    from .parsing import ParseError, iter_pages

    path = storage_path(cfg, job)
    if not path.is_file() or path.stat().st_size != job["bytes"]:
        raise ParseError("Stored source is missing or changed. Restore the original before resubmitting.")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != job["sha256"]:
            raise ParseError("Stored source checksum changed. Current records are unchanged.")

    pages_seen = 0

    def source():
        nonlocal pages_seen
        with closing(iter_pages(path, job["format"])) as parsed:
            for page in parsed:
                if page["number"] != pages_seen + 1:
                    raise ParseError("Parser returned non-sequential pages. Current records are unchanged.")
                pages_seen += 1
                if pages_seen == 1 or pages_seen % 10 == 0 or page["method"] == "ocr":
                    with engine.begin() as c:
                        progress.checkpoint(c, pages_done=pages_seen)
                else:
                    progress.unit_completed()
                yield page

    def bounded_size(used, item, count):
        n = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
        if n > 512 * 1024 or used + n > 8 * 1024**2 or count > 5000:
            raise ParseError("Candidate readings exceed the storage limit. No partial result was published.")
        return used + n

    readings = []
    size = 0
    with closing(source()) as stream:
        for item in extract_invoices(stream):
            size = bounded_size(size, item, len(readings) + 1)
            readings.append(item)
            progress.unit_completed()
    if not pages_seen:
        raise ParseError("No source pages were read.")
    if readings:
        with engine.begin() as c:
            progress.checkpoint(c, stage="validating", pages_done=pages_seen)
        size = 0  # Findings also count toward the final publication budget.
        for count, item in enumerate(readings, 1):
            item["issues"] = [*validate(item["fields"], item["line_items"]), *item.get("issues", [])]
            size = bounded_size(size, item, count)
            progress.unit_completed()
    with engine.begin() as c:
        progress.checkpoint(c, stage="comparing", pages_done=pages_seen)
    # Compare versioned snapshots without pinning the run or holding a DB connection during matching.
    with engine.connect() as c:
        current = (
            c.execute(
                select(
                    db.invoices.c.id,
                    db.invoices.c.fields,
                    db.invoices.c.original_fields,
                    db.invoices.c.first_page,
                    db.invoices.c.last_page,
                    db.invoices.c.version,
                ).where(db.invoices.c.document_id == job["id"])
            )
            .mappings()
            .all()
        )
    entries = []
    for n, entry in enumerate(_match_candidates(current, readings), 1):
        entries.append({"run_id": job["run_id"], "number": n, "entry": entry})
        progress.unit_completed()
    unmatched = len(current) - sum(row["entry"]["current_invoice_id"] is not None for row in entries)
    with engine.begin() as c:
        progress.checkpoint(c)
        if entries:
            c.execute(insert(candidates), entries)
        db.record(
            c,
            job["id"],
            "recheck_completed",
            f"Published {len(entries)} candidate reading(s). Current records unchanged.",
        )
        progress.checkpoint(
            c, status="completed", stage="completed", invoice_count=len(entries), unmatched_current=unmatched
        )


@contextmanager
def _snapshot(engine):
    # All counts, listed jobs, history and candidate pages in a response refer to one DB snapshot.
    with engine.connect() as c:
        if c.dialect.name == "postgresql":
            c.execution_options(isolation_level="REPEATABLE READ")
        elif c.dialect.name == "sqlite":
            c.exec_driver_sql("BEGIN")  # sqlite's legacy transaction mode doesn't begin on SELECT.
        yield c


def _job_list(c):
    d, r = db.documents.c, runs.c
    # Retries are document work. Only independent rechecks belong in the second branch.
    docs = (
        select(
            d.id.label("document_id"),
            d.filename,
            d.status,
            d.stage,
            d.attempts,
            d.pages_done,
            func.coalesce(r.created_at, d.created_at).label("submitted_at"),
            d.lease_until,
            r.started_at,
            r.stage_at,
            r.id.label("run_id"),
            func.coalesce(r.kind, "document").label("kind"),
        )
        .select_from(db.documents.outerjoin(runs, and_(r.document_id == d.id, r.kind == "retry", _active)))
        .where(d.status.in_(ACTIVE))
    )
    rechecks = (
        select(
            d.id,
            d.filename,
            r.status,
            r.stage,
            r.attempts,
            r.pages_done,
            r.created_at,
            r.lease_until,
            r.started_at,
            r.stage_at,
            r.id,
            r.kind,
        )
        .select_from(runs.join(db.documents))
        .where(r.kind == "recheck", _active)
    )
    jobs = docs.union_all(rechecks).subquery()
    q = (
        select(jobs)
        .order_by(case((jobs.c.status == "processing", 0), else_=1), jobs.c.submitted_at, jobs.c.document_id)
        .limit(JOB_LIMIT)
    )
    rows = [dict(row) for row in c.execute(q).mappings()]
    now = time.time()
    for row in rows:
        expires = row.pop("lease_until")
        row["lease_expired"] = (
            expires <= now if row["status"] == "processing" and expires is not None else None
        )
        started, stage_at = row.pop("started_at"), row.pop("stage_at")
        if row["kind"] == "recheck":
            timeline = [{"stage": "recheck_queued", "at": row["submitted_at"]}]
            if started:
                timeline.append({"stage": "recheck_started", "at": started})
            if stage_at and row["stage"] in ("validating", "comparing"):
                timeline.append({"stage": row["stage"], "at": stage_at})
        else:
            e = db.events.c
            recent = c.execute(
                select(e.at, e.stage)
                .where(
                    e.document_id == row["document_id"],
                    e.stage.in_(("queued", "parsing", "extracting", "validating")),
                )
                .order_by(e.id.desc())
                .limit(6)
            ).mappings()
            timeline = []
            for event in recent:
                timeline.append(dict(event))
                if event["stage"] == "queued":
                    break
            timeline.reverse()
        row["timeline"] = timeline
    return rows


def matrix(engine):
    d = db.documents.c
    with _snapshot(engine) as c:
        as_of = db.stamp()
        zero = dict.fromkeys((*STATUSES, "total", "needs_review", "attention"), 0)
        # Aliases are normalized on upload; include observed unknown formats instead of dropping a count.
        formats = {fmt: zero.copy() for fmt in FORMATS - {"jpeg", "tif"}}
        grouped = select(d.format, d.status, d.needs_review, func.count()).group_by(
            d.format, d.status, d.needs_review
        )
        for fmt, status, review, count in c.execute(grouped):
            bucket = formats.setdefault(fmt, zero.copy())
            bucket[status] = bucket.get(status, 0) + count
            bucket["total"] += count
            if review:
                bucket["needs_review"] += count
            if review or status == "failed":
                bucket["attention"] += count
        summary = {k: sum(v.get(k, 0) for v in formats.values()) for k in zero}
        rechecks = dict.fromkeys(STATUSES, 0)
        rechecks.update(
            c.execute(
                select(runs.c.status, func.count()).where(runs.c.kind == "recheck").group_by(runs.c.status)
            ).all()
        )
        return {
            "as_of": as_of,
            "summary": summary,
            "formats": [{"format": k, **formats[k]} for k in sorted(formats)],
            "rechecks": rechecks,
            "active_total": sum(summary[s] + rechecks[s] for s in ACTIVE),
            "active_jobs": _job_list(c),
        }


def operations_router(engine, cfg, auth):
    router = APIRouter(prefix="/api/v1", tags=["Processing operations"], dependencies=[Depends(auth.actor)])

    @router.get("/operations/matrix")
    def get_matrix(response: Response):
        response.headers.update(PRIVATE)
        return matrix(engine)

    @router.post("/documents/{id}/resubmit", status_code=202)
    def resubmit(
        id: str,
        body: Resubmission,
        response: Response,
        who: str = Depends(auth.actor),
        idempotency_key: Annotated[UUID | None, Header()] = None,
        x_expected_status: Annotated[Literal["failed", "completed"] | None, Header()] = None,
    ):
        response.headers.update(PRIVATE)
        return enqueue(
            engine, id, body.reason, who, str(idempotency_key) if idempotency_key else None, x_expected_status
        )

    @router.get("/documents/{id}/runs")
    def run_history(
        id: str,
        response: Response,
        limit: int = Query(10, ge=1, le=50),
        offset: int = Query(0, ge=0),
        run_id: UUID | None = None,
        record_offset: int = Query(0, ge=0),
        record_limit: int = Query(1, ge=1, le=5),
    ):
        response.headers.update(PRIVATE)
        with _snapshot(engine) as c:
            doc = _document(c, id)
            where = runs.c.document_id == id
            rows = c.execute(
                select(*(runs.c[k] for k in RUN_FIELDS))
                .where(where)
                .order_by(runs.c.created_at.desc(), runs.c.id.desc())
                .limit(limit)
                .offset(offset)
            ).mappings()
            history = [dict(r) for r in rows]
            selected = (
                c.execute(select(*(runs.c[k] for k in RUN_FIELDS)).where(where, runs.c.id == str(run_id)))
                .mappings()
                .first()
                if run_id
                else next(iter(history), None)
            )
            if run_id and not selected:
                raise HTTPException(404, "Run not found for this document.")
            result = None
            if selected and selected["kind"] == "recheck" and selected["status"] == "completed":
                records = c.scalars(
                    select(candidates.c.entry)
                    .where(candidates.c.run_id == selected["id"])
                    .order_by(candidates.c.number)
                    .limit(record_limit)
                    .offset(record_offset)
                ).all()
                result = {
                    "run_id": selected["id"],
                    "total": selected["invoice_count"],
                    "offset": record_offset,
                    "unmatched_current": selected["unmatched_current"],
                    "records": records,
                }
            return {
                "document_id": id,
                "current": {
                    k: doc[k]
                    for k in ("status", "stage", "pages_done", "invoice_count", "needs_review", "attempts")
                },
                "runs": history,
                "selected": dict(selected) if selected else None,
                "result": result,
                "active_run_id": c.scalar(select(runs.c.id).where(where, _active)),
                "total": c.scalar(select(func.count()).select_from(runs).where(where)),
            }

    return router
