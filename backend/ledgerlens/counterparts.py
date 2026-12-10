"""Read-only discovery across completed documents, separate from saving a comparison."""

from difflib import SequenceMatcher
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel
from sqlalchemy import select

from .db import documents, invoices
from .finance import _value
from .review import _num, identity, normalized


class Counterpart(BaseModel):
    invoice_id: str
    document_id: str
    filename: str
    first_page: int
    version: int
    supplier_name: str | None
    invoice_number: str | None
    currency: str | None
    invoice_date: str | None
    total: str | None
    basis: Literal["identity", "supporting"]
    signals: list[
        Literal["supplier_name", "similar_supplier", "invoice_number", "currency", "invoice_date", "total"]
    ]


class Suggestions(BaseModel):
    invoice_id: str
    status: Literal["suggested", "ambiguous", "missing", "partial"]
    candidates: list[Counterpart]
    has_more: bool
    scan_limited: bool


PRIMARY = ("supplier_name", "invoice_number", "currency")
SUPPORT_SCAN = 256


def clues(fields):
    # Use extraction's existing identifier/date checks. Blanks, placeholders and
    # invalid values are not evidence. The wire values remain exactly as stored.
    return {
        **{k: _value(k, normalized(fields.get(k))) for k in PRIMARY},
        "invoice_date": _value("invoice_date", str(fields.get("invoice_date") or "")),
        "total": _num(fields.get("total")),
    }


def supporting_signals(a, b):
    if any(a[k] and b[k] and a[k] != b[k] for k in ("invoice_number", "currency")):
        return []
    # Don't reinterpret two complete but different identities as an incomplete one.
    if all(a[k] and b[k] for k in PRIMARY):
        return []
    number = a["invoice_number"] and a["invoice_number"] == b["invoice_number"]
    currency = a["currency"] and a["currency"] == b["currency"]
    date = a["invoice_date"] and a["invoice_date"] == b["invoice_date"]
    amount = currency and a["total"] is not None and a["total"] == b["total"]
    supplier = None
    x, y = a["supplier_name"], b["supplier_name"]
    if x and y:
        if x == y:
            supplier = "supplier_name"
        elif (
            (date or amount)
            and min(len(x), len(y)) >= 5
            and SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.90
        ):
            supplier = "similar_supplier"
        else:
            return []
    if not ((number and supplier) or ((number or supplier) and (date or amount))):
        return []
    return ([supplier] if supplier else []) + [
        k
        for k, matches in (
            ("invoice_number", number),
            ("currency", currency),
            ("invoice_date", date),
            ("total", amount),
        )
        if matches
    ]


def candidate(row, basis, signals):
    return Counterpart(
        **{k: row[k] for k in ("invoice_id", "document_id", "filename", "first_page", "version")},
        **{k: row["fields"].get(k) for k in (*PRIMARY, "invoice_date", "total")},
        basis=basis,
        signals=signals,
    )


def discover(conn, invoice_id, limit):
    records = (
        select(
            invoices.c.id.label("invoice_id"),
            invoices.c.document_id,
            documents.c.filename,
            invoices.c.first_page,
            invoices.c.version,
            invoices.c.fields,
        )
        .join(documents, documents.c.id == invoices.c.document_id)
        .where(documents.c.status == "completed")
    )
    source = conn.execute(records.where(invoices.c.id == invoice_id)).mappings().one_or_none()
    if source is None:
        raise HTTPException(404, "Processed invoice not found.")
    peers = records.where(invoices.c.document_id != source["document_id"]).order_by(invoices.c.id)
    a = clues(source["fields"])
    found = []
    limited = False
    key = identity(a)
    if key:
        exact = peers.where(invoices.c.identity == key).limit(limit + 1)
        found = [candidate(row, "identity", PRIMARY) for row in conn.execute(exact).mappings()]
        peers = peers.where(invoices.c.identity.is_(None))
    if not found and (a["supplier_name"] or a["invoice_number"]):
        for i, row in enumerate(conn.execute(peers.limit(SUPPORT_SCAN + 1)).mappings()):
            if i == SUPPORT_SCAN:
                limited = True
                break
            if signals := supporting_signals(a, clues(row["fields"])):
                found.append(candidate(row, "supporting", signals))
        # Keep invoice-ID order for ties; the score orders review, not acceptance.
        found.sort(
            key=lambda p: ("invoice_number" in p.signals, "supplier_name" in p.signals, len(p.signals)),
            reverse=True,
        )
    return Suggestions(
        invoice_id=invoice_id,
        status="ambiguous"
        if len(found) > 1
        else "partial"
        if limited
        else "suggested"
        if found
        else "missing",
        candidates=found[:limit],
        has_more=len(found) > limit,
        scan_limited=limited,
    )


def counterpart_router(engine, auth):
    router = APIRouter(prefix="/api/v1", tags=["Reconciliation"], dependencies=[Depends(auth.actor)])

    @router.get("/invoices/{id}/counterparts", response_model=Suggestions)
    def counterparts(
        id: Annotated[str, Path(min_length=1, max_length=36)], limit: int = Query(5, ge=1, le=10)
    ):
        """Suggest other completed documents' current invoices. Return the exact supplier/number/currency
        tier if present, regardless of total. Otherwise check up to 256 eligible invoices in ID order for
        supporting clues. `has_more` means additional known candidates; `scan_limited` means unexamined
        records. `partial` is neither a unique nor a missing finding. No pair is selected or saved.
        """
        with engine.connect() as conn:
            return discover(conn, id, limit)

    return router
