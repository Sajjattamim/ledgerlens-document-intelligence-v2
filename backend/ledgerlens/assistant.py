"""Single-workspace, browser-only assistant; mount before schema initialization."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select

from . import assistant_actions, assistant_model
from .assistant_contract import (
    Answer,
    AssistantStatus,
    Chat,
    DocumentView,
    QueueSummary,
    RecordChoice,
    Source,
)
from .assistant_http import PrivateRoute
from .assistant_language import lookup_term, text
from .db import documents, invoices
from .sessions import PRIVATE

SOURCE_LIMIT = 6


def queue_summary(c):
    rows = c.execute(select(documents.c.status, func.count()).group_by(documents.c.status))
    counts = {status: 0 for status in ("queued", "processing", "completed", "failed")}
    counts.update(dict(rows.all()))
    return QueueSummary(
        **counts,
        total=sum(counts.values()),
        needs_review=c.scalar(select(func.count()).select_from(documents).where(documents.c.needs_review)),
    )


def selected_document(c, doc_id):
    row = (
        c.execute(
            select(
                documents.c.id,
                documents.c.filename,
                documents.c.status,
                documents.c.invoice_count,
                documents.c.attempts,
            ).where(documents.c.id == doc_id)
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "Document not found.", headers=PRIVATE)
    # Do not load page text, whole invoice JSON, line items, original blobs or evidence dumps.
    records = c.execute(
        select(
            invoices.c.id,
            invoices.c.version,
            invoices.c.first_page.label("page"),
            func.substr(invoices.c.fields["invoice_number"].as_string(), 1, 256).label("number"),
        )
        .where(invoices.c.document_id == doc_id)
        .order_by(invoices.c.first_page, invoices.c.id)
        .limit(SOURCE_LIMIT)
    ).mappings()
    return DocumentView(**row, records=[RecordChoice(**r) for r in records])


def answer(engine, body, actor, limits):
    topic, lang, status, model = assistant_model.interpret(body, actor, limits)
    out = Answer(
        topic=topic,
        language=lang,
        reply="",
        mode="azure" if model else "local",
        actual_model=model,
        model_status=status,
        inference_verified=model is not None,
    )
    if topic in ("help", "unsupported"):
        out.reply = text(topic, lang)
        return out
    with engine.connect() as c:
        if topic == "queue":
            out.summary = queue_summary(c)
            out.reply = text(topic, lang, **out.summary.model_dump())
        elif topic in ("review", "lookup"):
            if topic == "review":
                condition = documents.c.needs_review.is_(True)
                count = c.scalar(select(func.count()).select_from(documents).where(condition))
            else:
                term = lookup_term(body.message)
                if not term:
                    out.reply = text("phrase", lang)
                    return out
                condition = func.lower(documents.c.filename).contains(term.lower(), autoescape=True)
            rows = c.execute(
                select(documents.c.id.label("document_id"), documents.c.filename)
                .where(condition)
                .order_by(documents.c.created_at.desc(), documents.c.id)
                .limit(SOURCE_LIMIT)
            ).mappings()
            out.sources = [Source(**r) for r in rows]
            out.reply = text(topic, lang, count=count if topic == "review" else len(out.sources))
        elif body.document_id is None:
            out.reply = text("select", lang)
        else:
            doc = selected_document(c, body.document_id)
            out.document = doc
            out.sources = [Source(document_id=doc.id, filename=doc.filename)]
            out.reply = text(topic, lang, status=text(doc.status, lang), count=doc.invoice_count)
    return out


def assistant_router(engine, cfg, auth):
    """Owned mount point: app.include_router(assistant_router(engine, cfg, auth))."""
    router = APIRouter(prefix="/api/v1/assistant", tags=["Workspace assistant"], route_class=PrivateRoute)
    limits = assistant_model.Limits()

    def browser(request: Request, response: Response, user: str = Depends(auth.actor)):
        # Only successful BrowserAuth cookie validation sets this (not a header, Basic user or API key).
        if not getattr(request.state, "csrf", None):
            raise HTTPException(403, "A signed-in browser session is required.", headers=PRIVATE)
        response.headers.update(PRIVATE)
        return user

    def limited(user: str = Depends(browser)):
        limits.take(user, "workflow")
        return user

    @router.get("/status", response_model=AssistantStatus)
    def status(who: str = Depends(browser)):
        return assistant_model.status()

    @router.post("/chat", response_model=Answer)
    def chat(body: Chat, who: str = Depends(limited)):
        return answer(engine, body, who, limits)

    assistant_actions.mount(router, engine, limited)
    return router
