"""Source-preserving finance review. Decimal math never drives a transaction."""

import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from sqlalchemy import and_, func, insert, or_, select, update

from .db import documents, invoices, record, revisions

FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "currency",
    "subtotal",
    "tax",
    "total",
    "due_date",
)
TEXT = {"supplier_name", "customer_name", "invoice_number"}
MONEY = {"subtotal", "tax", "total"}
DUPLICATE = "duplicate_invoice"
# The worker stores untagged issue lists. Replace only codes owned by
# finance.validate and duplicate detection. All others describe the source:
# editing a value is not a dismissal of its extraction history.
_RECOMPUTED_CODES = {
    DUPLICATE,
    "currency_mismatch",
    "currency_precision",
    "date_order",
    "invalid_amount",
    "invalid_currency",
    "invalid_date",
    "invalid_field",
    "line_sum_mismatch",
    "line_total_mismatch",
    "missing_field",
    "total_mismatch",
}


class ReviewConflict(Exception):
    pass


def normalized(s):
    return " ".join(unicodedata.normalize("NFKC", str(s or "")).casefold().split())


def identity(fields):
    parts = [normalized(fields.get(k)) for k in ("supplier_name", "invoice_number", "currency")]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest() if all(parts) else None


def portal(fields):
    name = normalized(fields.get("supplier_name"))
    if name in {"at&t", "at&t mobility", "at&t mobility llc", "at&t wireless", "at&t inc."}:
        return {"provider": "AT&T", "url": "https://www.att.com/acctsvcs/fastpay/"}
    return None


def _num(s):
    if s is None or len(str(s)) > 48 or not re.fullmatch(r"[+-]?\d{1,24}(?:\.\d{1,12})?", str(s).strip()):
        return None
    try:
        return Decimal(str(s))
    except InvalidOperation:
        return None


def compare_fields(left, right):
    rows = []
    for field in FIELDS:
        a, b = left.get(field), right.get(field)
        if field == "due_date" and not (a or b):
            continue  # Optional; not a mismatch if neither source prints a due date.
        delta = None
        if a in (None, "") or b in (None, ""):
            status = "missing"
        elif field in MONEY:
            x, y = _num(a), _num(b)
            cur, other = left.get("currency"), right.get("currency")
            if not cur or not other or x is None or y is None:
                status = "missing"
            elif normalized(cur) != normalized(other):
                status = "mismatch"  # No FX conversion or cross-currency subtraction.
            else:
                status = "match" if x == y else "mismatch"
                delta = format(y - x, "f")
        else:
            status = "match" if normalized(a) == normalized(b) else "mismatch"
        rows.append({"field": field, "left": a, "right": b, "status": status, "delta": delta})
    states = {r["status"] for r in rows}
    return {
        "status": "mismatch" if "mismatch" in states else "incomplete" if "missing" in states else "match",
        "rows": rows,
    }


def expose_invoice(c, item, history=False):
    data = {
        k: item[k]
        for k in (
            "id",
            "document_id",
            "original_fields",
            "fields",
            "line_items",
            "evidence",
            "issues",
            "first_page",
            "last_page",
            "method",
            "version",
        )
    }
    data["payment_portal"] = portal(item["fields"])
    if history:
        q = (
            select(
                revisions.c.at,
                revisions.c.actor,
                revisions.c.reason,
                revisions.c.before,
                revisions.c.after,
                revisions.c.version,
            )
            .where(revisions.c.invoice_id == item["id"])
            .order_by(revisions.c.id.desc())
        )
        data["history"] = [dict(v) for v in c.execute(q).mappings()]
    return data


def refresh_review(c, doc_id):
    # SQLite issue writers already hold the write lock. At PostgreSQL READ
    # COMMITTED, wait for the parent *before* taking the invoice snapshot.
    # NO KEY UPDATE serializes flag writers without blocking FK references.
    if c.dialect.name == "postgresql":
        c.execute(select(documents.c.id).where(documents.c.id == doc_id).with_for_update(key_share=True))
    children = select(invoices.c.id).where(invoices.c.document_id == doc_id)
    has_issues = children.where(func.json_array_length(invoices.c.issues) > 0).exists()
    needs_review = or_(has_issues, and_(documents.c.status == "completed", ~children.exists()))
    c.execute(update(documents).where(documents.c.id == doc_id).values(needs_review=needs_review))


def lock_identities(c, keys):
    if c.dialect.name == "postgresql":
        from sqlalchemy import text

        for key in sorted(k for k in set(keys) if k):
            num = int.from_bytes(bytes.fromhex(key[:16]), byteorder="big", signed=True)
            c.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": num})


def refresh_duplicates(c, keys, *, edited_document=None):
    # Both callers hold the identity locks. The worker's new invoices are
    # still unpublished; all shared parents are refreshed in document order.
    # Include the edited parent even if its invoice has left every group.
    touched = {edited_document} if edited_document is not None else set()
    for key in sorted(k for k in set(keys) if k):
        rows = (
            c.execute(
                select(invoices.c.id, invoices.c.document_id, invoices.c.issues).where(
                    invoices.c.identity == key
                )
            )
            .mappings()
            .all()
        )
        for row in rows:
            issues = [x for x in row["issues"] if x["code"] != DUPLICATE]
            if len(rows) > 1:
                issues.append(
                    {
                        "code": DUPLICATE,
                        "field": "invoice_number",
                        "message": "Another record has the same supplier, invoice number and currency. Compare the sources.",
                    }
                )
            if row["issues"] != issues:
                c.execute(update(invoices).where(invoices.c.id == row["id"]).values(issues=issues))
            touched.add(row["document_id"])
    for d in sorted(touched):
        refresh_review(c, d)


def change(c, invoice_id, version, changes, reason, actor, *, receipt_only=False):
    from .finance import validate

    if not changes or not set(changes) <= set(FIELDS) or not reason.strip():
        raise ValueError("Choose known invoice fields and give a correction reason.")
    row = c.execute(select(invoices).where(invoices.c.id == invoice_id)).mappings().first()
    if row is None:
        raise KeyError(invoice_id)
    fields = {
        **row["fields"],
        **{k: (v.strip() or None) if v is not None else None for k, v in changes.items()},
    }
    payload = {k: fields[k] for k in changes if fields[k] != row["fields"].get(k)}
    if row["version"] != version:
        raise ReviewConflict()
    if not payload:
        raise ValueError("No values changed.")
    previous = {k: row["fields"].get(k) for k in payload}
    issues = validate(fields, row["line_items"])
    issues.extend(x for x in row["issues"] if x["code"] not in _RECOMPUTED_CODES)
    new_key = identity(fields)
    keys = {row["identity"], new_key}
    lock_identities(c, keys)
    # Original fields and page evidence remain the machine extraction, never the edited record.
    result = c.execute(
        update(invoices)
        .where(invoices.c.id == invoice_id, invoices.c.version == version)
        .values(fields=fields, version=version + 1, issues=issues, identity=new_key)
    )
    if result.rowcount != 1:
        raise ReviewConflict()
    c.execute(
        insert(revisions).values(
            invoice_id=invoice_id,
            actor=actor,
            reason=reason.strip(),
            before=previous,
            after=payload,
            version=version + 1,
        )
    )
    refresh_duplicates(c, keys, edited_document=row["document_id"])
    record(c, row["document_id"], "corrected", f"Invoice revision {version + 1} saved and revalidated.")
    if receipt_only:
        return {"id": invoice_id, "version": version + 1, "changes": payload}
    return expose_invoice(
        c, c.execute(select(invoices).where(invoices.c.id == invoice_id)).mappings().one(), history=True
    )
