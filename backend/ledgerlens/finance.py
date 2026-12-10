"""Extract printed facts from numbered parser pages. Missing facts are never imputed."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from itertools import groupby

FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
    "due_date",
)
_MONEY = {"subtotal", "tax", "total"}
_LABELS = {
    "invoice_number": (
        "invoice number",
        "invoice no",
        "invoice #",
        "invoice id",
        "bill number",
        "bill no",
        "receipt number",
        "receipt #",
    ),
    "invoice_date": (
        "invoice date",
        "issue date",
        "bill date",
        "statement date",
        "date issued",
        "receipt date",
    ),
    "supplier_name": ("supplier name", "supplier", "vendor", "vendor name", "bill from", "billed by"),
    "customer_name": ("customer name", "customer", "bill to", "billed to", "client name"),
    "subtotal": ("subtotal", "sub total", "sub-total", "net amount", "total net amount", "total before tax"),
    "tax": ("tax", "vat", "sales tax", "total tax", "tax amount", "vat amount", "total vat amount"),
    "total": (
        "invoice total",
        "grand total",
        "total amount due",
        "amount due",
        "balance due",
        "total due",
        "total",
    ),
    "currency": ("currency", "currency code"),
    "due_date": ("due date", "payment due date", "due on"),
}
_LABEL_TO_FIELD = {label: key for key, labels in _LABELS.items() for label in labels}
_LABEL_RE = re.compile(
    r"^\s*("
    + "|".join(map(re.escape, sorted(_LABEL_TO_FIELD, key=len, reverse=True)))
    + r")\.?(?:\s*[:=]\s*|\s+|(?<=#)|$)(.*?)\s*$",
    re.IGNORECASE,
)
_PRIORITY = {"total": 1, "grand total": 2, "invoice total": 2}
# A copy designation or account-number label is not the start of a party name.
_PARTY_METADATA = re.compile(
    r"^(?:customer|supplier|vendor)\s+(?:copy|no|number|id|code|ref|reference)\b", re.IGNORECASE
)
# Supported circulating currencies. A bare dollar/yen sign does not identify an ISO currency.
_CURRENCY_TABLE = """
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
CAD CDF CHF CLF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS
GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW
KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD
NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD
SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UYW UZS
VES VND VUV WST XAF XCD XCG XOF XPF YER ZAR ZMW ZWG
"""
_CODES = frozenset(_CURRENCY_TABLE.split())
_SYMBOLS = {"$": None, "¥": None, "€": "EUR", "£": "GBP", "₹": "INR", "US$": "USD", "CA$": "CAD", "A$": "AUD"}
_NUMBER = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?"
_TOKEN = r"(?:US\$|CA\$|A\$|[A-Z]{3}|[€£$¥₹])"
_AMOUNT = re.compile(
    rf"([+-]?)\s*({_TOKEN})?\s*([+-]?)\s*([0-9][0-9., ]*)\s*({_TOKEN})?", re.IGNORECASE | re.ASCII
)
_PLACEHOLDER = re.compile(
    r"(?:n/?a|none|null|unknown|not (?:stated|available)|(?:customer|supplier|company) name|x+[.x-]*)",
    re.IGNORECASE,
)


def _money(raw: str) -> tuple[str | None, str | None]:
    raw = raw.strip().replace("−", "-").replace("\u202f", " ").replace("\xa0", " ")
    parens = raw.startswith("(") and raw.endswith(")")
    if parens:
        raw = raw[1:-1].strip()
    m = _AMOUNT.fullmatch(raw) if len(raw) <= 48 else None
    if not m or sum(map(bool, (parens, m[1], m[3]))) > 1:
        return None, None
    codes = set()
    for token in (m[2], m[5]):
        if not token:
            continue
        token = token.upper()
        code = _SYMBOLS.get(token, token)
        if code and code not in _CODES:
            return None, None
        if code:
            codes.add(code)
    if len(codes) > 1:
        return None, None
    digits = m[4].strip()
    if " " in digits:
        if not re.fullmatch(r"[0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]+)?", digits):
            return None, None
        digits = digits.replace(" ", "")
    if re.fullmatch(_NUMBER, digits):
        digits = digits.replace(",", "")
    elif re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]+", digits):
        digits = digits.replace(".", "").replace(",", ".")
    else:
        return None, None
    sign = "-" if parens or "-" in (m[1], m[3]) else ""
    return format(Decimal(sign + digits), "f"), next(iter(codes), None)


def _date(raw: str) -> str | None:
    raw = raw.removesuffix("T00:00:00")  # Date-formatted Excel cells can arrive as midnight timestamps.
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
            return date.fromisoformat(raw).isoformat()
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw, re.ASCII)
        if m:
            first, second, year = map(int, m.groups())
            if first == second or first > 12:
                return date(year, second, first).isoformat()
            if second > 12:
                return date(year, first, second).isoformat()
            return None
        for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(raw, fmt).date().isoformat()
            except ValueError:
                continue
    except ValueError:
        pass
    return None


def _value(key: str, raw: str) -> str | None:
    raw = raw.strip()
    if not raw or len(raw) > 240 or _PLACEHOLDER.fullmatch(raw):
        return None
    if key in _MONEY:
        return _money(raw)[0]
    if key in ("invoice_date", "due_date"):
        return _date(raw)
    if key == "currency":
        return raw.upper() if raw.upper() in _CODES else None
    if key == "invoice_number":
        return raw if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/#-]{0,79}", raw) else None
    return (
        raw
        if (
            any(c.isalpha() for c in raw)
            and _label(raw) not in _LABEL_TO_FIELD
            and not re.match(r"^\d+\s+.*(?:street|st|road|rd|ave|lane)\b", raw, re.IGNORECASE)
        )
        else None
    )


@dataclass
class _Draft:
    first: int
    last: int
    # Keep only the best priority; a tie with different values is unresolved.
    facts: dict = field(default_factory=dict)
    unreadable: dict = field(default_factory=dict)
    items: list = field(default_factory=list)
    seen: bool = False

    def offer(
        self, key: str, raw: str, proof: dict, priority: int = 3, *, establishes_record: bool = True
    ) -> None:
        if (value := _value(key, raw)) is None:
            if key == "total" and priority > 1:
                self.unreadable[key] = max(priority, self.unreadable.get(key, 0))
                # A masked explicit amount due still needs review. A generic heading,
                # blank grid or invalid identifier is not evidence of a record.
                self.seen |= bool(_PLACEHOLDER.fullmatch(raw.strip().strip("$£€¥₹ ")))
            return
        self.seen |= establishes_record
        old = self.facts.get(key)
        if old is None or old[0] < priority:
            self.facts[key] = (priority, value, proof)
        elif old[0] == priority and not _same_value(key, old[1], value):
            self.facts[key] = (priority, None, None)
        if key in _MONEY and (currency := _money(raw)[1]):
            self.offer("currency", currency, proof)

    def record(self) -> dict:
        fields, evidence = dict.fromkeys(FIELDS), {}
        for key, (priority, value, proof) in self.facts.items():
            if value is not None and priority >= self.unreadable.get(key, 0):
                fields[key], evidence[key] = value, proof
        conflicts = [
            {
                "code": "ambiguous_field",
                "field": k,
                "message": "Different values have equally strong printed labels.",
            }
            for k, (_, v, _) in self.facts.items()
            if v is None
        ]
        return {
            "fields": fields,
            "line_items": self.items,
            "evidence": evidence,
            "issues": conflicts,
            "first_page": self.first,
            "last_page": self.last,
            "method": "deterministic",
        }


def _same_value(key: str, left: str | None, right: str) -> bool:
    if left is None:
        return False
    if key in _MONEY:
        return Decimal(left) == Decimal(right)
    return left == right


_ITEM_KEYS = ("description", "quantity", "unit_price", "amount")
_ITEM_LABELS = {
    "description": "description",
    "item description": "description",
    "item": "description",
    "quantity": "quantity",
    "qty": "quantity",
    "unit price": "unit_price",
    "rate": "unit_price",
    "unit cost": "unit_price",
    "amount": "amount",
    "line total": "amount",
    "line amount": "amount",
}


def _label(s: str) -> str:
    return " ".join(s.lower().replace("_", " ").strip(" :.").split())


def _columns(cells: list[str]) -> dict[int, str]:
    labels = [_label(v) for v in cells]
    keys = [_LABEL_TO_FIELD.get(v) or _ITEM_LABELS.get(v) for v in labels]
    if "description" in keys and "amount" not in keys and "total" in labels:
        keys[labels.index("total")] = "amount"
    cols = {i: k for i, k in enumerate(keys) if k}
    return cols if len(set(cols.values())) >= 2 else {}


def _item(draft: _Draft, entries: dict) -> None:
    item: dict = dict.fromkeys(_ITEM_KEYS)
    proof, currencies = {}, {}
    for key, (raw, source) in entries.items():
        if key == "description":
            value = raw.strip() if len(raw) <= 512 and any(c.isalpha() for c in raw) else None
        elif key == "quantity":
            value = _money(raw)[0] if re.fullmatch(r"[+-]?" + _NUMBER, raw.strip()) else None
        else:
            value, code = _money(raw)
            if code:
                currencies["unit_price_currency" if key == "unit_price" else "currency"] = (code, source)
        if value is not None:
            item[key], proof[key] = value, source
    if item["description"] and any(item[k] is not None for k in _ITEM_KEYS[1:]):
        for key, (code, source) in currencies.items():
            item[key], proof[key] = code, source
            draft.offer("currency", code, source, priority=1)
        item["evidence"] = proof
        draft.items.append(item)
        draft.seen = True


_TITLE = re.compile(r"(?:tax invoice|invoice|receipt|billing statement)", re.IGNORECASE)
_PAYEE = re.compile(
    r"(?:payment to|(?:please mail check )?payable to:?|(?:[\w -]+ )?services provided by)\s+(.+?)\.?$",
    re.IGNORECASE,
)
_CHARGES = re.compile(
    r"(?:monthly (?:service )?charges(?:\s+.*)?|company fees & surcharges|government fees & taxes)",
    re.IGNORECASE,
)
_CHARGE = re.compile(r"\d{1,3}\.\s+(.+)")
# A currency-marked terminal price distinguishes numbered charges from numbered instructions.
_CHARGE_PRICE = re.compile(rf"(.+?)\s+([(-]?(?:{_TOKEN})\s*[-+]?{_NUMBER}\)?)$", re.IGNORECASE | re.ASCII)
_BARE_DUE = re.compile(r"due(?:\s*:\s*|\s+)(.{1,40})", re.IGNORECASE)
_DUE_BY = re.compile(
    r"by\s+(?:(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+)?"
    r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9} \d{4})\s*:\s*(.+)",
    re.IGNORECASE | re.ASCII,
)
_VAT_COLUMNS = re.compile(r"VAT\s*%\s+Net\s+amount\s+Total\s+VAT\s+Total", re.IGNORECASE)
_VAT_ROW = re.compile(rf"{_NUMBER}\s*%\s+(?:N/?A\s+)?({_NUMBER})\s+({_NUMBER})\s+({_NUMBER})", re.IGNORECASE)
_PRINTED_TOTAL = re.compile(
    r"(?:(?:payment )?terms:\s*)?(?:invoice total|grand total|total):\s*(.{1,48})", re.IGNORECASE
)


def _vat_summary(draft: _Draft, number: int, lines: list[str], i: int) -> None:
    """A rate-band amount alone is NOT the invoice total. Require a separate matching total."""
    if not i or i + 1 >= len(lines):
        return
    total = _PRINTED_TOTAL.fullmatch(lines[i - 1].strip())
    row = _VAT_ROW.fullmatch(lines[i + 1].strip())
    if not total or not row:
        return
    printed, gross = _money(total[1])[0], _money(row[3])[0]
    if gross is None or not _same_value("total", printed, gross):
        return
    following = next((lines[j].strip() for j in range(i + 2, len(lines)) if lines[j].strip()), "")
    if re.match(r"\d+(?:\.\d+)?\s*%", following):
        return  # Do not promote one band of a multi-rate breakdown.
    proof = {"page": number, "quote": "".join(lines[i : i + 2]).strip()}
    draft.offer("subtotal", row[1], proof)
    draft.offer("tax", row[2], proof)
    draft.offer("total", total[1], {"page": number, "quote": lines[i - 1].strip()}, priority=1)


def _parts(line: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*\|\s*|\t+| {2,}", line.strip())]


def _scan(draft: _Draft, number: int, lines: list[str]) -> None:
    columns, charges, usage_detail = {}, False, False
    previous = ""
    for i, line in enumerate(lines):
        text = line.strip()
        if not text:
            columns = {}
            continue
        prior, previous = previous, text
        proof = {"page": number, "quote": text}
        if _VAT_COLUMNS.fullmatch(text):
            if not usage_detail:
                _vat_summary(draft, number, lines, i)
            continue
        if re.match(
            r"(?:usage charge details|usage summary|call detail|summary of (?:usage charges|wireless data))\b",
            text,
            re.IGNORECASE,
        ):
            usage_detail = True
        elif re.match(
            r"(?:account summary|invoice summary|bill summary|monthly charges)\b", text, re.IGNORECASE
        ):
            usage_detail = False
        cells = _parts(text)
        if (header := _columns(cells)) and {"description", "amount"} <= set(header.values()):
            columns = header
            continue
        if columns and len(cells) > max(columns) and not _LABEL_RE.match(cells[0]):
            _item(draft, {k: (cells[j], proof) for j, k in columns.items() if k in _ITEM_KEYS})
            continue
        columns = {}
        if m := _LABEL_RE.fullmatch(text):
            label, raw = m[1].lower(), m[2]
            if _PARTY_METADATA.match(text):
                continue
            if usage_detail and label in ("subtotal", "sub total", "total", "tax"):
                continue  # A usage table subtotal is not an invoice subtotal.
            if not raw and i + 1 < len(lines) and not _LABEL_RE.match(lines[i + 1].strip()):
                raw = lines[i + 1].strip()
                proof["quote"] = (line + lines[i + 1]).strip()
            # A dated amount-due line contains two values. Parse the complete deadline
            # before accepting the price; never take the last number of arbitrary prose.
            if label.endswith("due") and (dated := _DUE_BY.fullmatch(raw)):
                deadline = f"{dated[1]} {dated[2]}"
                if _date(deadline):
                    draft.offer("due_date", deadline, proof)
                    raw = dated[3]
            draft.offer(_LABEL_TO_FIELD[label], raw, proof, _PRIORITY.get(label, 3))
        elif not usage_detail and (m := _BARE_DUE.fullmatch(text)):
            # A bare deadline can annotate a bill, but cannot establish one. Never borrow the next line.
            draft.offer("due_date", m[1], proof, establishes_record=False)
        elif m := _PAYEE.fullmatch(text):
            draft.offer("supplier_name", m[1], proof, 1)
        elif (
            i
            and i + 1 < len(lines)
            and re.match(r"P\.?\s*O\.? Box\b", lines[i + 1].strip(), re.IGNORECASE)
            and re.match(r"(?:account (?:no|number)|remit to|payable to)\b", prior, re.IGNORECASE)
        ):
            draft.offer("supplier_name", text, proof, 2)
        if _CHARGES.fullmatch(text):
            charges = True
        elif re.match(r"(?:total\b|news\b|usage summary|important information)", text, re.IGNORECASE):
            charges = False
        elif charges and (m := _CHARGE.fullmatch(text)):
            desc = m[1]
            # At most two continuation lines. Do not consume the next numbered item/heading.
            for end in range(i, min(len(lines), i + 3)):
                if end > i:
                    next_line = lines[end].strip()
                    if (
                        not next_line
                        or _CHARGE.match(next_line)
                        or _LABEL_RE.match(next_line)
                        or _CHARGES.match(next_line)
                    ):
                        break
                    desc += " " + next_line
                if price := _CHARGE_PRICE.fullmatch(desc):
                    proof["quote"] = "".join(lines[i : end + 1]).strip()
                    _item(draft, {"description": (price[1], proof), "amount": (price[2], proof)})
                    break


def _sections(text: str) -> Iterator[tuple[list[str], str | None, str | None, bool]]:
    """Split on printed headings / changes of printed ID, not form feeds or account IDs."""
    lines, ident, supplier, heading, has_total = [], None, None, False, False
    for line in text.splitlines(keepends=True):
        s = line.strip()
        m = _LABEL_RE.fullmatch(s)
        key = (
            _value("invoice_number", m[2])
            if m and _LABEL_TO_FIELD[m[1].lower()] == "invoice_number"
            else None
        )
        title = bool(_TITLE.fullmatch(s))
        # The first title often follows its own address block. Do not attach that
        # preamble to the previous page. Still split successive bills on one page.
        if lines and ((title and (heading or has_total)) or (key and ident and key != ident)):
            yield lines, ident, supplier, heading
            lines, ident, supplier, heading, has_total = [], None, None, False, False
        lines.append(line)
        heading |= title
        ident = key or ident
        if m and _LABEL_TO_FIELD[m[1].lower()] == "total" and _money(m[2])[0] is not None:
            has_total = True
        if m and _LABEL_TO_FIELD[m[1].lower()] == "supplier_name" and not _PARTY_METADATA.match(s):
            supplier = _value("supplier_name", m[2]) or supplier
    if lines:
        yield lines, ident, supplier, heading


def _col_name(index: int) -> str:
    out = ""
    while index:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cell_source(page: int, sheet: str | None, row: int, col: int, raw: str) -> dict:
    proof = {"page": page, "cell": f"{_col_name(col)}{row}", "row": row, "column": col, "quote": raw}
    if sheet:
        proof["sheet"] = sheet
    return proof


def _table_records(pages: Iterable[dict]) -> Iterator[dict]:
    columns, draft, item_register = {}, None, False
    for page in pages:
        number, sheet = page["number"], page.get("sheet")
        for offset, row in enumerate(page["rows"], page.get("row_start", 1)):
            cells = [str(v).strip() if v is not None else "" for v in row]
            if not any(cells):
                continue

            if header := _columns(cells):
                roles = set(header.values())
                # An amount and a supplier also occur in expenditure disclosures. Start a
                # register only on bill-specific columns; item tables need a parent bill.
                register = bool(roles & {"invoice_number", "invoice_date"}) or any(
                    _label(v)
                    in {"invoice total", "amount due", "balance due", "total amount due", "total due"}
                    for v in cells
                )
                columns = (
                    header
                    if register or (draft and draft.seen and {"description", "amount"} <= roles)
                    else {}
                )
                item_register = "description" in columns.values() and "invoice_number" in columns.values()
                continue
            first = _LABEL_TO_FIELD.get(_label(cells[0]))
            if first and sum(bool(v) for v in cells[1:]) == 1:
                columns = {}
                j = next((j for j in range(1, len(cells)) if cells[j]), 1)
                if (
                    draft
                    and first == "invoice_number"
                    and draft.facts.get(first, (None, None))[1] not in (None, cells[j])
                ):
                    yield draft.record()
                    draft = None
                draft = draft or _Draft(number, number)
                draft.last = number
                draft.offer(
                    first,
                    cells[j],
                    _cell_source(number, sheet, offset, j + 1, cells[j]),
                    _PRIORITY.get(_label(cells[0]), 3),
                )
                continue
            if not columns:
                continue
            values = {
                k: (cells[j], _cell_source(number, sheet, offset, j + 1, cells[j]))
                for j, k in columns.items()
                if j < len(cells) and cells[j]
            }
            if not values:
                continue
            if "description" not in columns.values() or item_register:
                if not any(
                    k in {"invoice_number", "invoice_date", "total"} and _value(k, raw) is not None
                    for k, (raw, _) in values.items()
                ):
                    continue  # A supplier alone is not an invoice, even beneath a recognized header.
                same = (
                    item_register
                    and draft
                    and all(
                        k not in values or draft.facts.get(k, (0, None))[1] in (None, values[k][0])
                        for k in ("invoice_number", "supplier_name", "currency")
                    )
                    and "invoice_number" in values
                )
                if draft and not same:
                    if draft.seen:
                        yield draft.record()
                    draft = None
            draft = draft or _Draft(number, number)
            draft.last = number
            for k, (raw, proof) in values.items():
                if k in FIELDS:
                    draft.offer(k, raw, proof)
            _item(draft, {k: v for k, v in values.items() if k in _ITEM_KEYS})
    if draft and draft.seen:
        yield draft.record()


def _text_records(pages: Iterable[dict], provider) -> Iterator[dict]:
    from .provider import MAX_CHARS, MAX_PAGES

    draft = None
    # Keep complete invoice sections only, and only on explicit opt-in. Never send
    # a truncated prefix (a contradiction could be in the omitted portion).
    context: dict[int, str] | None = {}

    def finish(draft):
        record = draft.record()
        if provider is not None:
            blocked = {k for k in draft.facts.keys() | draft.unreadable.keys() if record["fields"][k] is None}
            return provider.apply(record, context, blocked)
        return record

    for page in pages:
        number = page["number"]
        for lines, ident, supplier, heading in _sections(page["text"]):
            prev = draft.facts.get("invoice_number", (0, None))[1] if draft else None
            old_supplier = draft.facts.get("supplier_name", (0, None))[1] if draft else None
            changed_issuer = supplier and old_supplier and supplier.casefold() != old_supplier.casefold()
            if draft and (
                (prev and ident and prev != ident)
                or (heading and changed_issuer and ident)
                or (heading and not (prev and ident == prev) and (not draft.seen or "total" in draft.facts))
            ):
                if draft.seen:
                    yield finish(draft)
                draft = None
                context = {}
            draft = draft or _Draft(number, number)
            draft.last = number
            # A title may introduce an unfamiliar layout, but an empty form with
            # only a title, field captions and grid lines is not an invoice.
            if heading and not draft.seen:
                draft.seen = any(
                    any(c.isalnum() for c in s)
                    and not s.endswith((":", "="))
                    and not _TITLE.fullmatch(s)
                    and _label(s) not in _LABEL_TO_FIELD
                    and _label(s) not in _ITEM_LABELS
                    for s in map(str.strip, lines)
                )
            _scan(draft, number, lines)
            if provider is not None and context is not None:
                size = sum(map(len, lines)) + sum(map(len, context.values()))
                if size > MAX_CHARS or (number not in context and len(context) >= MAX_PAGES):
                    context = None
                else:
                    context[number] = context.get(number, "") + "".join(lines)
    if draft and draft.seen:
        yield finish(draft)


_FROM_ENV = object()


def extract_invoices(pages: Iterable[dict], *, provider=_FROM_ENV) -> Iterator[dict]:
    """Yield JSON-ready records. Spreadsheet header scope ends at the sheet boundary."""
    from .provider import configured_provider

    if provider is _FROM_ENV:
        provider = configured_provider()
    for (tabular, _), group in groupby(pages, key=lambda p: ("rows" in p, p.get("sheet"))):
        if tabular:
            yield from _table_records(group)
        else:
            yield from _text_records(group, provider)


_SCALES = {
    **dict.fromkeys(
        [
            "BIF",
            "CLP",
            "DJF",
            "GNF",
            "ISK",
            "JPY",
            "KMF",
            "KRW",
            "PYG",
            "RWF",
            "UGX",
            "VND",
            "VUV",
            "XAF",
            "XOF",
            "XPF",
        ],
        0,
    ),
    **dict.fromkeys(["BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"], 3),
    "CLF": 4,
    "UYW": 4,
}
_DECIMAL = re.compile(r"[+-]?[0-9]{1,24}(?:\.[0-9]{1,12})?")


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def validate(fields: dict, line_items: Iterable[dict]) -> list[dict]:
    """Return review findings without mutating/repairing inputs. No float arithmetic or FX."""
    issues = []

    def flag(code, key, message):
        issues.append({"code": code, "field": key, "message": message})

    currency = fields.get("currency")
    unit = (
        Decimal((0, (1,), -_SCALES.get(currency, 2)))
        if isinstance(currency, str) and currency in _CODES
        else None
    )

    def number(raw, path, *, minor_units=False):
        if _blank(raw):
            return None
        if not isinstance(raw, (str, int, Decimal)) or not _DECIMAL.fullmatch(str(raw)):
            flag(
                "invalid_amount",
                path,
                "Expected a finite plain decimal, without currency symbols or exponents.",
            )
            return None
        value = Decimal(str(raw))
        if minor_units and unit is not None and value != value.quantize(unit):
            flag(
                "currency_precision",
                path,
                f"The printed amount is not a multiple of the minor unit for {currency}.",
            )
            return None
        return value

    # Isolate calculations from the caller's rounding mode / precision / traps.
    # Each operand has at most 36 digits; allow room for products and sums.
    with localcontext(Context(prec=80, rounding=ROUND_HALF_UP)):
        nums, dates = {}, {}
        for key in FIELDS:
            raw = fields.get(key)
            if _blank(raw):
                if key != "due_date":
                    flag("missing_field", key, "No supported value. Review the source.")
            elif key == "currency" and unit is None:
                flag("invalid_currency", key, "Expected a supported three-letter ISO currency code.")
            elif key in _MONEY:
                nums[key] = number(raw, key, minor_units=True)
            elif key in ("invoice_date", "due_date"):
                if isinstance(raw, str) and _date(raw) == raw:
                    dates[key] = raw
                else:
                    flag("invalid_date", key, "Expected an actual calendar date in YYYY-MM-DD form.")
            elif key != "currency" and (not isinstance(raw, str) or not _value(key, raw)):
                flag("invalid_field", key, "Expected an identifiable, non-placeholder value.")

        if len(dates) == 2 and dates["due_date"] < dates["invoice_date"]:
            flag("date_order", "due_date", "Due date precedes the invoice date.")
        if (
            unit is not None
            and all(nums.get(k) is not None for k in _MONEY)
            and nums["subtotal"] + nums["tax"] != nums["total"]
        ):
            flag(
                "total_mismatch",
                "total",
                "Printed subtotal plus tax differs from total. Check adjustments, prior balances or other charges.",
            )

        complete, count, line_sum = True, 0, Decimal(0)
        for i, item in enumerate(line_items):
            count += 1
            path = f"line_items[{i}]"
            if not isinstance(item, dict):
                flag("invalid_field", path, "Expected a line item.")
                complete = False
                continue
            if _blank(item.get("description")):
                flag("missing_field", path + ".description", "Line item has no description.")
            if _blank(item.get("amount")):
                flag("missing_field", path + ".amount", "Line item has no printed extension amount.")
            foreign = [
                k
                for k in ("currency", "unit_price_currency")
                if item.get(k) is not None and item[k] != currency
            ]
            if foreign:
                flag(
                    "currency_mismatch",
                    path + "." + foreign[0],
                    "Cannot compare this line in the invoice currency.",
                )
                complete = False
                continue
            amount = number(item.get("amount"), path + ".amount", minor_units=True)
            qty = number(item.get("quantity"), path + ".quantity")
            price = number(item.get("unit_price"), path + ".unit_price")
            if amount is None:
                complete = False
                continue
            line_sum += amount
            if (
                unit is not None
                and qty is not None
                and price is not None
                and (qty * price).quantize(unit) != amount
            ):
                flag(
                    "line_total_mismatch",
                    path + ".amount",
                    "Quantity × unit price differs from the printed line amount after rounding.",
                )
        if (
            count
            and complete
            and unit is not None
            and nums.get("subtotal") is not None
            and line_sum != nums["subtotal"]
        ):
            flag(
                "line_sum_mismatch",
                "subtotal",
                "Sum of printed line amounts differs from subtotal; check coverage or adjustments.",
            )
    return issues
