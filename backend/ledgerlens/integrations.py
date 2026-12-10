"""Workspace-scoped machine credentials and a content-free, replayable automation feed."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    and_,
    case,
    delete,
    desc,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    text,
    tuple_,
    update,
)

from .accounts import account_version
from .db import events, meta, uid

PREFIX = "/api/v1"
PRIVATE = {
    "Cache-Control": "private, no-store",
    "Vary": "Cookie, Authorization",
    "Referrer-Policy": "no-referrer",
}
SCOPES = {
    "documents:read": (
        "Document status",
        "List document metadata, progress, history and operational counts.",
    ),
    "documents:upload": (
        "Upload attachments",
        "Submit supported files for processing; receive document receipts.",
    ),
    "documents:reprocess": (
        "Resubmit documents",
        "Request a retry or a separate recheck without silently replacing reviewed data.",
    ),
    "invoices:read": (
        "Read extracted records",
        "Read invoice fields, field evidence, revisions and saved comparisons.",
    ),
    "invoices:correct": (
        "Correct an invoice",
        "Apply a version-checked correction with a reason and read the result.",
    ),
    "sources:read": (
        "Read source evidence",
        "Read individual page text or rendered previews, which may contain personal data.",
    ),
    "search:read": ("Search documents", "Read matching document names and source text snippets."),
    "reconcile:write": (
        "Compare records",
        "Compare two extracted invoices and save the values and discrepancy.",
    ),
    "events:read": (
        "Poll event feed",
        "Read delivery IDs, document IDs, stages and timestamps; no bill contents.",
    ),
}
keys = Table(
    "integration_keys",
    meta,
    Column("id", String(36), primary_key=True, default=uid),
    Column("prefix", String(30), unique=True, nullable=False),
    Column("secret_hash", String(64), nullable=False),
    Column("name", String(80), nullable=False),
    Column("scopes", JSON, nullable=False),
    Column("created_by", String(80), nullable=False, index=True),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
    Column("last_used_at", Float),
    Column("revoked_at", Float),
    Column("window_bucket", Integer, nullable=False, default=0),
    Column("window_count", Integer, nullable=False, default=0),
)
key_audit = Table(
    "integration_key_audit",
    meta,
    Column("id", Integer, primary_key=True),
    Column("key_id", String(36), ForeignKey("integration_keys.id"), nullable=False, index=True),
    Column("at", Float, nullable=False, index=True),
    Column("event", String(16), nullable=False),
    Column("actor", String(100), nullable=False),
    Column("operation", String(72), nullable=False),
)
feed = Table(
    "integration_feed",
    meta,
    Column("id", Integer, primary_key=True),
    Column("event_id", Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, unique=True),
)
TOKEN = re.compile(r"(llk_[0-9a-f]{16})\.[A-Za-z0-9_-]{43}\Z")
ID = r"[A-Za-z0-9_-]{1,64}"
# No wildcard authority: new app endpoints deny machine identities until explicitly mapped.
ROUTES = [
    (m, re.compile(PREFIX + p + r"\Z"), slug, set(scopes.split()))
    for m, p, slug, scopes in [
        ("GET", "/integrations/whoami", "identity", ""),
        ("GET", "/integrations/events", "poll_events", "events:read"),
        ("GET", "/documents", "document_list", "documents:read"),
        ("POST", "/documents", "document_upload", "documents:upload"),
        ("GET", f"/documents/{ID}", "document_detail", "documents:read invoices:read"),
        ("GET", f"/documents/{ID}/status", "document_status", "documents:read"),
        ("GET", f"/documents/{ID}/history", "document_history", "documents:read"),
        ("GET", f"/documents/{ID}/results", "document_results", "invoices:read"),
        ("GET", f"/documents/{ID}/pages/[0-9]+", "page_text", "sources:read"),
        ("GET", f"/documents/{ID}/pages/[0-9]+/preview", "page_preview", "sources:read"),
        ("POST", f"/documents/{ID}/reprocess", "failed_retry", "documents:reprocess"),
        ("POST", f"/documents/{ID}/resubmit", "document_resubmit", "documents:reprocess"),
        ("GET", f"/documents/{ID}/runs", "processing_runs", "documents:read invoices:read sources:read"),
        ("GET", "/operations/matrix", "processing_matrix", "documents:read"),
        ("GET", f"/invoices/{ID}", "invoice_read", "invoices:read"),
        ("PATCH", f"/invoices/{ID}", "invoice_correction", "invoices:correct"),
        ("GET", "/search", "document_search", "search:read"),
        ("POST", "/reconciliation", "compare_invoices", "reconcile:write"),
        ("GET", f"/reconciliation/{ID}", "read_comparison", "invoices:read"),
    ]
]


class NewKey(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(min_length=1, max_length=len(SCOPES))
    expires_in_days: int = Field(ge=1, le=90)


class KeyMetadata(BaseModel):
    id: str
    prefix: str
    name: str
    scopes: list[str]
    created_by: str
    created_at: str
    expires_at: str
    last_used_at: str | None
    revoked_at: str | None


class KeyResult(BaseModel):
    key: KeyMetadata


class IssuedKey(KeyResult):
    secret: str = Field(description="One-time disclosure. Copy to the integration credential vault.")


class ScopeDescription(BaseModel):
    id: str
    label: str
    description: str


class KeyList(BaseModel):
    keys: list[KeyMetadata]
    scope_catalog: list[ScopeDescription]
    base_path: str
    can_manage: bool
    active_count: int = Field(0, description="Admin only. The first active_count keys are all active keys.")
    next_inactive_cursor: str | None = Field(
        None, description="Admin only. Exclusive cursor for the next inactive page, or null at the end."
    )


class FeedEvent(BaseModel):
    id: int
    document_id: str
    stage: str
    at: str


class FeedPage(BaseModel):
    events: list[FeedEvent]
    next_cursor: int
    has_more: bool


def admins():
    return {v.strip() for v in os.getenv("LEDGERLENS_INTEGRATION_ADMINS", "").split(",") if v.strip()}


def iso(ts):
    return None if ts is None else datetime.fromtimestamp(ts, UTC).isoformat(timespec="milliseconds")


def metadata(row):
    return {
        **{k: row[k] for k in ("id", "prefix", "name", "scopes", "created_by")},
        **{k: iso(row[k]) for k in ("created_at", "expires_at", "last_used_at", "revoked_at")},
    }


def key_inventory(conn, inactive_limit: int, inactive_cursor: str | None):
    active = and_(keys.c.revoked_at.is_(None), keys.c.expires_at > time.time())
    public = [keys.c[name] for name in KeyMetadata.model_fields]
    inactive = select(*public).where(~active)
    if inactive_cursor is not None:
        invalid = HTTPException(422, "Invalid inactive history cursor.", headers=PRIVATE)
        if not re.fullmatch(ID, inactive_cursor):
            raise invalid
        # IDs and creation times are immutable. Resolve the boundary at DB precision,
        # not from the millisecond timestamps in the public metadata.
        created = conn.scalar(select(keys.c.created_at).where(keys.c.id == inactive_cursor, ~active))
        if created is None:
            raise invalid
        inactive = inactive.where(tuple_(keys.c.created_at, keys.c.id) < (created, inactive_cursor))
    history = (
        inactive.order_by(keys.c.created_at.desc(), keys.c.id.desc()).limit(inactive_limit + 1).subquery()
    )
    # Both groups use one statement snapshot, including during concurrent revocation.
    rows = (
        conn.execute(
            select(*public, literal(True).label("active"))
            .where(active)
            .union_all(select(history, literal(False).label("active")))
            .order_by(desc("active"), desc("created_at"), desc("id"))
        )
        .mappings()
        .all()
    )
    active_count = sum(r["active"] for r in rows)
    more = len(rows) > active_count + inactive_limit
    if more:
        rows.pop()  # Lookahead only; resume after the last returned history row.
    return {
        "keys": [metadata(r) for r in rows],
        "active_count": active_count,
        "next_inactive_cursor": rows[-1]["id"] if more else None,
    }


def locked(conn, number):
    if conn.dialect.name == "postgresql":
        conn.execute(text("SELECT pg_advisory_xact_lock(:n)"), {"n": number})
    elif conn.dialect.name == "sqlite":
        conn.exec_driver_sql("BEGIN IMMEDIATE")


def audit(conn, id, at, event, actor, operation):
    conn.execute(insert(key_audit).values(key_id=id, at=at, event=event, actor=actor, operation=operation))


def digest(raw):
    return hashlib.sha256(b"LedgerLens/integration/v1\x00" + raw.encode("ascii")).hexdigest()


def machine_actor(request, db, cfg, raw):
    invalid = HTTPException(401, "Invalid, expired or revoked integration key.", headers=PRIVATE)
    matched = TOKEN.fullmatch(raw)
    if not matched:
        raise invalid
    now = time.time()
    bucket = int(now // 60)
    try:
        rpm = max(1, min(int(os.getenv("LEDGERLENS_INTEGRATION_RPM", "120")), 3600))
    except ValueError:
        rpm = 120
    with db.begin() as c:
        row = c.execute(select(keys).where(keys.c.prefix == matched[1])).mappings().first()
        if (
            not row
            or not hmac.compare_digest(row["secret_hash"], digest(raw))
            or row["revoked_at"] is not None
            or row["expires_at"] <= now
            or row["created_by"] not in admins()
            or not account_version(cfg.users, row["created_by"])
        ):
            raise invalid
        who = "integration:" + row["id"]
        hit = c.execute(
            update(keys)
            .where(
                keys.c.id == row["id"],
                keys.c.revoked_at.is_(None),
                keys.c.expires_at > now,
                or_(keys.c.window_bucket != bucket, keys.c.window_count < rpm),
            )
            .values(
                window_bucket=bucket,
                window_count=case((keys.c.window_bucket == bucket, keys.c.window_count + 1), else_=1),
                last_used_at=now,
            )
        )
        if hit.rowcount != 1:
            # Distinguish a concurrently revoked credential from a quota hit.
            still = c.execute(
                select(keys.c.revoked_at, keys.c.expires_at).where(keys.c.id == row["id"])
            ).first()
            if not still or still.revoked_at is not None or still.expires_at <= now:
                raise invalid
            raise HTTPException(
                429,
                "Integration request limit reached.",
                headers={**PRIVATE, "Retry-After": str(max(1, 60 - int(now) % 60))},
            )
        operation = "not_allowed"
        allowed = False
        for method, rx, slug, required in ROUTES:
            if method == request.method and rx.fullmatch(request.url.path):
                need = required
                if slug == "document_list" and any(
                    k in request.query_params for k in ("invoice_number", "supplier", "currency")
                ):
                    need = required | {"invoices:read"}
                allowed = need.issubset(row["scopes"])
                operation = slug
                break
        audit(c, row["id"], now, "request" if allowed else "denied", who, operation)
        # Bound routine audit retention to 30 days, pruning small batches once per calling minute.
        if row["window_bucket"] != bucket:
            stale = (
                select(key_audit.c.id)
                .where(key_audit.c.at < now - 30 * 86400)
                .order_by(key_audit.c.id)
                .limit(300)
            )
            c.execute(delete(key_audit).where(key_audit.c.id.in_(stale)))
    if not allowed:
        raise HTTPException(
            403, "This integration key is not permitted to perform this operation.", headers=PRIVATE
        )
    request.state.integration_key = {**metadata(row), "last_used_at": iso(now)}
    return who


def integration_router(engine, auth):
    api = APIRouter(prefix=PREFIX + "/integrations")
    actor = auth.actor

    def browser(request: Request, who: str = Depends(actor)):
        if not getattr(request.state, "csrf", None):
            raise HTTPException(403, "Use a signed-in operator session.", headers=PRIVATE)
        return who

    def manager(who: str = Depends(browser)):
        if who not in admins():
            raise HTTPException(
                403, "Only a designated integration administrator can manage keys.", headers=PRIVATE
            )
        return who

    @api.get("/keys", response_model=KeyList, response_model_exclude_unset=True)
    def list_keys(
        response: Response,
        who: str = Depends(browser),
        inactive_limit: int = Query(
            25, ge=1, le=100, description="Maximum revoked or expired keys per page."
        ),
        inactive_cursor: str | None = Query(
            None, max_length=36, description="Pass next_inactive_cursor verbatim."
        ),
    ):
        manage = who in admins()
        response.headers.update(PRIVATE)
        inventory = {"keys": []}
        if manage:
            with engine.connect() as c:
                inventory = key_inventory(c, inactive_limit, inactive_cursor)
        return {
            **inventory,
            "scope_catalog": [{"id": k, "label": v[0], "description": v[1]} for k, v in SCOPES.items()],
            "base_path": PREFIX,
            "can_manage": manage,
        }

    @api.post("/keys", status_code=201, response_model=IssuedKey)
    def new_key(body: NewKey, response: Response, who: str = Depends(manager)):
        name = body.name.strip()
        if (
            not name
            or not name.isprintable()
            or set(body.scopes) - SCOPES.keys()
            or len(body.scopes) != len(set(body.scopes))
        ):
            raise HTTPException(422, "Supply a printable name and a unique set of listed scopes.")
        response.headers.update(PRIVATE)
        now = time.time()
        pk = uid()
        prefix = "llk_" + secrets.token_hex(8)
        raw = prefix + "." + secrets.token_urlsafe(32)
        with engine.begin() as c:
            locked(c, 553190224)
            count = c.execute(
                select(func.count())
                .select_from(keys)
                .where(keys.c.revoked_at.is_(None), keys.c.expires_at > now)
            ).scalar_one()
            if count >= 50:
                raise HTTPException(
                    409, "There are already 50 active integration keys; revoke an unused key first."
                )
            c.execute(
                insert(keys).values(
                    id=pk,
                    prefix=prefix,
                    secret_hash=digest(raw),
                    name=name,
                    scopes=sorted(body.scopes),
                    created_by=who,
                    created_at=now,
                    expires_at=now + body.expires_in_days * 86400,
                )
            )
            audit(c, pk, now, "created", who, "key_create")
            val = metadata(c.execute(select(keys).where(keys.c.id == pk)).mappings().one())
        return {"key": val, "secret": raw}

    @api.post("/keys/{id}/revoke", response_model=KeyResult)
    def revoke(id: str, response: Response, who: str = Depends(manager)):
        response.headers.update(PRIVATE)
        now = time.time()
        with engine.begin() as c:
            result = c.execute(
                update(keys).where(keys.c.id == id, keys.c.revoked_at.is_(None)).values(revoked_at=now)
            )
            r = c.execute(select(keys).where(keys.c.id == id)).mappings().first()
            if not r:
                raise HTTPException(404, "Key not found.")
            if result.rowcount:
                audit(c, id, now, "revoked", who, "key_revoke")
            return {"key": metadata(r)}

    @api.get("/audit")
    def audit_list(response: Response, who: str = Depends(manager), limit: int = Query(50, ge=1, le=200)):
        response.headers.update(PRIVATE)
        with engine.connect() as c:
            rows = c.execute(select(key_audit).order_by(key_audit.c.id.desc()).limit(limit)).mappings()
            return {"entries": [{**r, "at": iso(r["at"])} for r in rows]}

    @api.get("/whoami", response_model=KeyMetadata)
    def whoami(request: Request, response: Response, _: str = Depends(actor)):
        response.headers.update(PRIVATE)
        val = getattr(request.state, "integration_key", None)
        if not val:
            raise HTTPException(403, "Use an integration bearer key.", headers=PRIVATE)
        return val

    @api.get("/events", response_model=FeedPage)
    def event_feed(
        response: Response,
        after: int = Query(0, ge=0, le=2**63 - 1),
        limit: int = Query(100, ge=1, le=200),
        _: str = Depends(actor),
    ):
        response.headers.update(PRIVATE)
        with engine.begin() as c:
            locked(c, 553190225)
            # PG sequence values can commit out of order. Serialize publication (not source writers)
            # and assign a delivery cursor only to visible, committed events.
            missing = (
                select(events.c.id)
                .where(~exists(select(feed.c.id).where(feed.c.event_id == events.c.id)))
                .order_by(events.c.id)
                .limit(257)
            )
            ids = c.execute(missing).scalars().all()
            if ids:
                c.execute(insert(feed), [{"event_id": id} for id in ids[:256]])
            rows = (
                c.execute(
                    select(feed.c.id, events.c.document_id, events.c.stage, events.c.at)
                    .join(events, events.c.id == feed.c.event_id)
                    .where(feed.c.id > after)
                    .order_by(feed.c.id)
                    .limit(limit + 1)
                )
                .mappings()
                .all()
            )
            items = [dict(x) for x in rows[:limit]]
            return {
                "events": items,
                "next_cursor": items[-1]["id"] if items else after,
                "has_more": len(rows) > limit or len(ids) > 256,
            }

    return api
