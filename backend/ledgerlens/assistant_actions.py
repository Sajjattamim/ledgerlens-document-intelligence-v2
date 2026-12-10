"""Single-use, session-bound proposals. Nothing here accepts instructions from the model or source text."""

import hashlib
import secrets
import time
import unicodedata
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import JSON, Column, Float, ForeignKey, String, Table, delete, func, insert, select, update

from . import db, review
from .assistant_contract import Id, Input, Language
from .assistant_language import text
from .sessions import IDLE, PRIVATE, digest, session_token

TTL = 300
# At most one immutable preview per live browser session. Logout/rotation deletes it via the FK.
proposals = Table(
    "assistant_proposals",
    db.meta,
    Column(
        "session_hash",
        String(64),
        ForeignKey("browser_sessions.token_hash", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("proposal_hash", String(64), nullable=False, unique=True),
    Column("actor", String(80), nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
    Column("payload", JSON, nullable=False),
)


def safe_text(value):
    # A single, visible value in the review card must match exactly what will be persisted.
    if any(
        unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp")
        or ch in "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
        for ch in value
    ):
        raise ValueError("Choose visible text.")
    return value


Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=240), AfterValidator(safe_text)
]
Value = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256), AfterValidator(safe_text)
]
Token = Annotated[str, StringConstraints(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]{43}$")]


class Draft(Input):
    document_id: Id
    reason: Reason
    language: Language = "en"


class Correct(Draft):
    action: Literal["correct_field"]
    invoice_id: Id
    version: int = Field(ge=1, le=2147483646)
    field: str = Field(min_length=1, max_length=24)
    value: (
        Value | None
    )  # Explicit null clears the selected field; omitted or blank is not a clear instruction.

    @field_validator("field")
    @classmethod
    def known_field(cls, name):
        if name not in review.FIELDS:
            raise ValueError("Unknown invoice field.")
        return name


class Retry(Draft):
    action: Literal["retry_document"]
    attempts: int = Field(ge=0, le=2147483647)


class Reference(Input):
    proposal_id: Token


class Confirm(Reference):
    confirmed: bool

    @field_validator("confirmed")
    @classmethod
    def explicit(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation required.")
        return value


class Preview(BaseModel):
    action: Literal["correct_field", "retry_document"]
    document_id: Id
    filename: str
    invoice_id: Id | None = None
    invoice_number: str | None = None
    page: int | None = None
    field: str
    before: str | None
    after: str | None
    version_kind: Literal["invoice_revision", "document_attempt"]
    expected_version: int
    reason: str
    language: Language
    summary: str
    expires_at: float


class Proposal(Preview):
    proposal_id: Token


class Receipt(BaseModel):
    document_id: Id
    invoice_id: Id | None = None
    version: int | None = None
    reply: str
    language: Language


def now():
    return time.time()


def token_hash(token):
    return hashlib.sha256(b"LedgerLens/assistant/proposal/v1\0" + token.encode("ascii")).hexdigest()


def conflict():
    return HTTPException(
        409,
        "This proposal is no longer available. Recheck the source and prepare a new one.",
        headers=PRIVATE,
    )


def authorized_session(c, request, user):
    # Serialize prepare/replace/consume with each other and with session deletion. Do not store raw cookies.
    if c.dialect.name == "sqlite":
        c.exec_driver_sql("BEGIN IMMEDIATE")
    sessions = db.browser_sessions
    ts = now()
    session = c.scalar(
        select(sessions.c.token_hash)
        .where(
            sessions.c.token_hash == digest(session_token(request)),
            sessions.c.username == user,
            sessions.c.expires_at > ts,
            sessions.c.last_seen > ts - IDLE,
        )
        .with_for_update()
    )
    if session is None:
        raise HTTPException(401, "Authentication required.", headers=PRIVATE)
    return session


def preview(c, body):
    doc = (
        c.execute(
            select(db.documents.c.filename, db.documents.c.status, db.documents.c.attempts).where(
                db.documents.c.id == body.document_id
            )
        )
        .mappings()
        .first()
    )
    if doc is None:
        raise HTTPException(404, "Document not found.", headers=PRIVATE)
    common = {
        "document_id": body.document_id,
        "filename": doc["filename"],
        "action": body.action,
        "language": body.language,
        "reason": body.reason,
        "expires_at": now() + TTL,
    }
    if isinstance(body, Retry):
        if doc["status"] != "failed" or doc["attempts"] != body.attempts:
            raise conflict()
        return Preview(
            **common,
            field="status",
            before="failed",
            after="queued",
            version_kind="document_attempt",
            expected_version=body.attempts,
            summary=text("proposed_retry", body.language),
        )
    inv = db.invoices.c
    row = (
        c.execute(
            select(
                inv.version,
                inv.first_page,
                inv.fields[body.field].as_string().label("current"),
                inv.fields["invoice_number"].as_string().label("number"),
            ).where(inv.id == body.invoice_id, inv.document_id == body.document_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(404, "Invoice not found in this document.", headers=PRIVATE)
    if doc["status"] != "completed" or row["version"] != body.version:
        raise conflict()
    if row["current"] == body.value:
        raise HTTPException(422, "The proposal would not change this field.", headers=PRIVATE)
    return Preview(
        **common,
        invoice_id=body.invoice_id,
        invoice_number=row["number"],
        page=row["first_page"],
        field=body.field,
        before=row["current"],
        after=body.value,
        expected_version=body.version,
        version_kind="invoice_revision",
        summary=text("proposed_correction", body.language),
    )


def apply(c, p, user):
    if p.action == "correct_field":
        try:
            saved = review.change(c, p.invoice_id, p.expected_version, {p.field: p.after}, p.reason, user)
        except (review.ReviewConflict, KeyError, ValueError):
            raise conflict() from None
        return Receipt(
            document_id=p.document_id,
            invoice_id=p.invoice_id,
            version=saved["version"],
            language=p.language,
            reply=text("saved", p.language, version=saved["version"]),
        )
    # Match the existing failed-document retry, with an additional guard on the attempt the user saw.
    d = db.documents.c
    saved = select(func.count()).select_from(db.pages).where(db.pages.c.document_id == p.document_id)
    published = select(db.invoices.c.id).where(db.invoices.c.document_id == p.document_id).exists()
    result = c.execute(
        update(db.documents)
        .where(d.id == p.document_id, d.status == "failed", d.attempts == p.expected_version, ~published)
        .values(
            status="queued",
            stage="queued",
            error=None,
            pages_done=saved.scalar_subquery(),
            lease_id=None,
            lease_until=None,
        )
    )
    if result.rowcount != 1:
        raise conflict()
    db.record(c, p.document_id, "queued", f"Reviewed assistant retry by {user}: {p.reason}")
    return Receipt(document_id=p.document_id, language=p.language, reply=text("requeued", p.language))


def mount(router, engine, limited):
    @router.post("/proposals", response_model=Proposal)
    def prepare(
        body: Annotated[Correct | Retry, Field(discriminator="action")],
        request: Request,
        who: str = Depends(limited),
    ):
        with engine.begin() as c:
            session = authorized_session(c, request, who)
            p = preview(c, body)
            token = secrets.token_urlsafe(32)
            c.execute(delete(proposals).where(proposals.c.session_hash == session))
            c.execute(
                insert(proposals).values(
                    session_hash=session,
                    actor=who,
                    proposal_hash=token_hash(token),
                    expires_at=p.expires_at,
                    payload=p.model_dump(),
                )
            )
        return Proposal(**p.model_dump(), proposal_id=token)

    def consume(c, request, who, token):
        session = authorized_session(c, request, who)
        row = c.scalar(
            delete(proposals)
            .where(
                proposals.c.session_hash == session,
                proposals.c.actor == who,
                proposals.c.proposal_hash == token_hash(token),
                proposals.c.expires_at > now(),
            )
            .returning(proposals.c.payload)
        )
        if row is None:
            raise conflict()
        return Preview.model_validate(row)

    @router.post("/proposals/confirm", response_model=Receipt)
    def confirm(body: Confirm, request: Request, who: str = Depends(limited)):
        with engine.begin() as c:
            p = consume(c, request, who, body.proposal_id)
            return apply(c, p, who)

    @router.post("/proposals/cancel", status_code=204)
    def cancel(body: Reference, request: Request, who: str = Depends(limited)):
        with engine.begin() as c:
            consume(c, request, who, body.proposal_id)
        return Response(status_code=204, headers=PRIVATE)
