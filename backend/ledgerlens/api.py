"""HTTP boundary for a single authenticated team workspace. Heavy work stays in the worker."""

import json
import os
import threading

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, insert, select, update
from starlette.datastructures import UploadFile
from starlette.responses import FileResponse

from . import db as schema
from .assistant import assistant_router
from .contract import AuthContract
from .counterparts import counterpart_router

from .db import comparisons, documents, events, invoices, pages
from .guards import PrivateWorkspaceAPI, RequestGuards
from .intake import UploadIntake
from .integrations import integration_router
from .operations import operations_router
from .review import FIELDS, ReviewConflict, change, compare_fields, expose_invoice
from .sessions import BrowserAuth, PRIVATE
from .settings import Settings
from .storage import accept, public, storage_path
from .training_download import training_router


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    changes: dict[str, Annotated[str, StringConstraints(max_length=256)] | None] = Field(
        min_length=1, max_length=len(FIELDS)
    )
    reason: str = Field(min_length=3, max_length=400)


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    left_id: str = Field(min_length=1, max_length=36)
    right_id: str = Field(min_length=1, max_length=36)


def required(c, table, pk):
    row = c.execute(select(table).where(table.c.id == pk)).mappings().first()
    if row is None:
        raise HTTPException(404, "Record not found.")
    return row


def create_app(settings=None):
    cfg = settings or Settings.from_env()
    engine = schema.connect(cfg)

    @asynccontextmanager
    async def life(app):
        schema.initialize(engine)
        yield
        engine.dispose()

    app = PrivateWorkspaceAPI(
        title="LedgerLens", version="1.1", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.db = engine
    app.add_middleware(RequestGuards, max_bytes=cfg.max_request)
    auth = BrowserAuth(cfg, engine)
    actor = auth.actor
    render_lock = threading.Lock()
    intake = UploadIntake(cfg)
    app.include_router(auth.router())
    app.include_router(integration_router(engine, auth))
    app.include_router(assistant_router(engine, cfg, auth))
    app.include_router(operations_router(engine, cfg, auth))
    app.include_router(counterpart_router(engine, auth))
    app.include_router(training_router(auth))
    api = APIRouter(prefix="/api/v1", dependencies=[Depends(actor)])

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        with engine.connect() as c:
            c.execute(select(schema.versions.c.version)).scalar_one()
        return {"status": "ready"}

    @api.get("/session")
    def session(request: Request, response: Response, who: str = Depends(actor)):
        response.headers.update(PRIVATE)
        payload = {"user": who, "workspace": "LedgerLens"}
        if value := getattr(request.state, "csrf", None):
            payload["csrf_token"] = value
        return payload

    @api.get("/openapi.json", include_in_schema=False)
    def openapi():
        return app.openapi()

    @api.post(
        "/documents",
        status_code=202,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "properties": {
                                "files": {"type": "array", "items": {"type": "string", "format": "binary"}}
                            },
                            "required": ["files"],
                        }
                    }
                },
            }
        },
    )
    async def upload(request: Request):
        async with intake.form(request) as form:
            files = form.getlist("files")
            if (
                not files
                or any(not isinstance(f, UploadFile) for f in files)
                or any(k != "files" for k in form)
            ):
                raise HTTPException(422, "Send attachments in multipart field files.")
            batch = await run_in_threadpool(accept, cfg, engine, files)
            machine = getattr(request.state, "integration_key", None)
            if machine is not None and "documents:read" not in machine["scopes"]:
                return {
                    "documents": [
                        {k: item[k] for k in ("id", "status", "duplicate")} for item in batch["documents"]
                    ]
                }
            return batch

    @api.get("/documents")
    def list_docs(
        limit: int = Query(100, ge=1, le=250),
        offset: int = Query(0, ge=0),
        review: bool | None = None,
        status: Literal["queued", "processing", "completed", "failed"] | None = None,
        invoice_number: str | None = Query(None, min_length=1, max_length=256),
        supplier: str | None = Query(None, min_length=1, max_length=256),
        currency: str | None = Query(None, min_length=3, max_length=3),
    ):
        filters = []
        if review is not None:
            filters.append(documents.c.needs_review == review)
        if status:
            filters.append(documents.c.status == status)
        metadata = [
            (k, v)
            for k, v in (
                ("invoice_number", invoice_number),
                ("supplier_name", supplier),
                ("currency", currency),
            )
            if v is not None
        ]
        if metadata:
            matches = select(invoices.c.document_id).where(
                *(func.lower(invoices.c.fields[k].as_string()) == v.strip().lower() for k, v in metadata)
            )
            filters.append(documents.c.id.in_(matches))
        with engine.connect() as c:
            counts = dict(
                c.execute(select(documents.c.status, func.count()).group_by(documents.c.status)).all()
            )
            summary = {s: counts.get(s, 0) for s in ("queued", "processing", "completed", "failed")}
            summary.update(
                total=sum(counts.values()),
                needs_review=c.execute(
                    select(func.count()).select_from(documents).where(documents.c.needs_review)
                ).scalar_one(),
            )
            total = c.execute(select(func.count()).select_from(documents).where(*filters)).scalar_one()
            rows = c.execute(
                select(documents)
                .where(*filters)
                .order_by(documents.c.created_at.desc(), documents.c.id)
                .offset(offset)
                .limit(limit)
            ).mappings()
            return {"documents": [public(row) for row in rows], "total": total, "summary": summary}

    def history(c, id):
        return [
            dict(r)
            for r in c.execute(
                select(events.c.at, events.c.stage, events.c.message)
                .where(events.c.document_id == id)
                .order_by(events.c.id)
            ).mappings()
        ]

    def records(c, id):
        return [
            expose_invoice(c, row)
            for row in c.execute(
                select(invoices)
                .where(invoices.c.document_id == id)
                .order_by(invoices.c.first_page, invoices.c.id)
            ).mappings()
        ]

    @api.get("/documents/{id}")
    def details(id: str):
        with engine.connect() as c:
            doc = required(c, documents, id)
            pg = c.execute(
                select(pages.c.number, pages.c.label, pages.c.method)
                .where(pages.c.document_id == id)
                .order_by(pages.c.number)
            ).mappings()
            return {
                **public(doc),
                "pages": [dict(p) for p in pg],
                "invoices": records(c, id),
                "events": history(c, id),
            }

    @api.get("/documents/{id}/status")
    def status_info(id: str):
        with engine.connect() as c:
            return public(required(c, documents, id))

    @api.get("/documents/{id}/history")
    def get_history(id: str):
        with engine.connect() as c:
            required(c, documents, id)
            return {"events": history(c, id)}

    @api.get("/documents/{id}/results")
    def results(id: str):
        with engine.connect() as c:
            required(c, documents, id)
            return {"invoices": records(c, id)}

    def page_at(c, id, n):
        p = (
            c.execute(
                select(pages.c.number, pages.c.label, pages.c.method, pages.c.text).where(
                    pages.c.document_id == id, pages.c.number == n
                )
            )
            .mappings()
            .first()
        )
        if p is None:
            raise HTTPException(404, "Page not found.")
        return dict(p)

    @api.get("/documents/{id}/pages/{number}")
    def page(id: str, number: int):
        with engine.connect() as c:
            return page_at(c, id, number)

    @api.get("/documents/{id}/pages/{number}/preview")
    def preview(id: str, number: int):
        with engine.connect() as c:
            doc = required(c, documents, id)
            pg = page_at(c, id, number)
        if pg["method"] not in ("ocr", "native"):
            raise HTTPException(404, "This page has a text preview.")
        from .parsing import ParseError, render_preview

        try:
            # PDFium is not thread-safe inside a process.
            with render_lock:
                image = render_preview(storage_path(cfg, doc), doc["format"], number)
        except (ParseError, OSError, ValueError):
            raise HTTPException(422, "Preview unavailable for this page.") from None
        if not image:
            raise HTTPException(404, "No image preview.")
        return Response(
            image,
            media_type="image/png",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @api.post("/documents/{id}/reprocess", status_code=202)
    def retry_doc(id: str, request: Request):
        with engine.begin() as c:
            saved_pages = select(func.count()).select_from(pages).where(pages.c.document_id == id)
            has_published = select(invoices.c.id).where(invoices.c.document_id == id).exists()
            requeued = c.execute(
                update(documents)
                .where(documents.c.id == id, documents.c.status == "failed", ~has_published)
                .values(
                    status="queued",
                    stage="queued",
                    error=None,
                    pages_done=saved_pages.scalar_subquery(),
                    lease_id=None,
                    lease_until=None,
                )
            )
            if requeued.rowcount != 1:
                required(c, documents, id)
                raise HTTPException(409, "Only failed documents without published invoices can be retried.")
            schema.record(c, id, "queued", "Retry requested by a reviewer.")
            machine = getattr(request.state, "integration_key", None)
            if machine is not None and "documents:read" not in machine["scopes"]:
                return {"id": id, "status": "queued"}
            return public(required(c, documents, id))

    @api.get("/invoices/{id}")
    def invoice(id: str):
        with engine.connect() as c:
            return expose_invoice(c, required(c, invoices, id), True)

    @api.patch("/invoices/{id}")
    def correct(id: str, body: Correction, request: Request, who: str = Depends(actor)):
        machine = getattr(request.state, "integration_key", None)
        receipt_only = machine is not None and "invoices:read" not in machine["scopes"]
        try:
            with engine.begin() as c:
                return change(c, id, body.version, body.changes, body.reason, who, receipt_only=receipt_only)
        except KeyError:
            raise HTTPException(404, "Invoice not found.") from None
        except ReviewConflict:
            raise HTTPException(409, "A newer revision exists. Reload before editing.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/reconciliation")
    def compare(body: Pair, who: str = Depends(actor)):
        if body.left_id == body.right_id:
            raise HTTPException(422, "Choose two different records.")
        with engine.begin() as c:
            left, right = (required(c, invoices, x) for x in (body.left_id, body.right_id))
            out = compare_fields(left["fields"], right["fields"])
            pk = schema.uid()
            c.execute(
                insert(comparisons).values(
                    id=pk,
                    left_id=body.left_id,
                    right_id=body.right_id,
                    left_version=left["version"],
                    right_version=right["version"],
                    actor=who,
                    result=out,
                )
            )
            return {"id": pk, **out}

    @api.get("/reconciliation/{id}")
    def saved_compare(id: str):
        with engine.connect() as c:
            row = required(c, comparisons, id)
            return {
                **{
                    k: row[k]
                    for k in ("id", "left_id", "right_id", "left_version", "right_version", "actor", "at")
                },
                **row["result"],
            }

    @api.get("/search")
    def search_docs(
        request: Request,
        q: str = Query(min_length=1, max_length=300),
        mode: Literal["keyword", "semantic", "hybrid"] = "keyword",
        limit: int = Query(30, ge=1, le=100),
    ):
        from .retrieval import SearchUnavailable, search

        if not q.strip():
            raise HTTPException(422, "Enter a search term.")
        query = (
            select(
                pages.c.document_id,
                documents.c.filename,
                pages.c.number.label("page"),
                pages.c.label,
                pages.c.text,
                pages.c.embedding,
            )
            .join(documents, documents.c.id == pages.c.document_id)
            .where(documents.c.status == "completed")
        )
        with engine.connect() as c:
            matches = []
            machine = getattr(request.state, "integration_key", None)
            if mode != "semantic" and (machine is None or "invoices:read" in machine["scopes"]):
                from sqlalchemy import or_

                # Search corrected metadata separately from immutable page evidence.
                keys = (
                    "invoice_number",
                    "supplier_name",
                    "customer_name",
                    "currency",
                    "invoice_date",
                    "due_date",
                    "total",
                )
                exact = (
                    select(
                        invoices.c.document_id, documents.c.filename, invoices.c.first_page, invoices.c.fields
                    )
                    .join(documents, documents.c.id == invoices.c.document_id)
                    .where(
                        documents.c.status == "completed",
                        or_(
                            *(func.lower(invoices.c.fields[k].as_string()) == q.strip().lower() for k in keys)
                        ),
                    )
                    .limit(limit)
                )
                for inv in c.execute(exact).mappings():
                    field = next(
                        (
                            k
                            for k in keys
                            if str(inv["fields"].get(k) or "").casefold() == q.strip().casefold()
                        ),
                        None,
                    )
                    if field:
                        matches.append(
                            dict(
                                document_id=inv["document_id"],
                                filename=inv["filename"],
                                page=inv["first_page"],
                                label="Current invoice fields",
                                snippet=f"{field.replace('_', ' ')}: {inv['fields'][field]}",
                                score=1.0,
                            )
                        )
            rows = c.execution_options(yield_per=64).execute(query).mappings()
            try:
                result = search(q, mode, rows, limit=limit)
            except SearchUnavailable as exc:
                raise HTTPException(503, str(exc)) from None
            if matches:
                by_page = {}
                for hit in [*matches, *result["results"]]:
                    by_page.setdefault((hit["document_id"], hit["page"]), hit)
                result["results"] = list(by_page.values())[:limit]
            return result

    @api.get("/evaluation")
    def evaluation():
        path = Path(os.getenv("LEDGERLENS_REPORT", "reports/evaluation.json"))
        if not path.is_file():
            return {"available": False, "report": None}
        return {"available": True, "report": json.loads(path.read_text())}

    @api.get("/walkthrough", response_class=FileResponse)
    def walkthrough():
        # Only this operator-designated recording is served; no request-supplied file paths.
        path = Path(os.getenv("LEDGERLENS_WALKTHROUGH", "reports/walkthrough.mp4"))
        if not path.is_file():
            raise HTTPException(404, "No walkthrough has been published.")
        return FileResponse(
            path,
            media_type="video/mp4",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    app.include_router(api)
    app.openapi = AuthContract(app)
    return app
