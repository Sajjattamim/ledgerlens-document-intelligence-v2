"""Explicit opt-in, bounded OpenAI-compatible extraction. Never handles uploaded files."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import selection
from .finance import _LABELS, _MONEY, FIELDS, _money, _same_value, _value

MAX_PAGES = 8
MAX_CHARS = 12_000
_MAX_RESPONSE = 64 * 1024
_PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "invoice-extraction-v1.txt"
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._/-]{0,63}")
# Provider-only roles still need an independently checkable printed relation.
_EXTRA_ROLES = {
    "issued by": "supplier_name",
    "service provider": "supplier_name",
    "seller": "supplier_name",
    "purchaser": "customer_name",
    "recipient": "customer_name",
    "buyer": "customer_name",
    "document number": "invoice_number",
    "date of issue": "invoice_date",
    "pay no later than": "due_date",
    "gross amount due": "total",
    "net before tax": "subtotal",
}
_ROLES = {**_EXTRA_ROLES, **{label: key for key, labels in _LABELS.items() for label in labels}}
_ROLE_LINE = re.compile(
    r"("
    + "|".join(map(re.escape, sorted(_ROLES, key=len, reverse=True)))
    + r")\.?(?:\s*[:=]\s*|\s+|(?<=#))(.+)",
    re.IGNORECASE,
)
_FACT_KEYS = {"field", "page", "quote", "value"}
_FACT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["field", "page", "quote", "value"],
    "properties": {
        "field": {"type": "string", "enum": list(FIELDS)},
        "page": {"type": "integer"},
        "quote": {"type": "string"},
        "value": {"type": "string"},
    },
}
_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "invoice_spans_v1",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["facts"],
            "properties": {"facts": {"type": "array", "items": _FACT_SCHEMA}},
        },
    },
}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key.")
    return obj


def _supported(key: str, raw: str, quote: str) -> str | None:
    # One complete labeled line (or a label and its adjacent value), not just a substring.
    lines = quote.splitlines()
    if not 1 <= len(lines) <= 2 or raw not in quote:
        return None
    m = _ROLE_LINE.fullmatch(" ".join(line.strip() for line in lines))
    if not m:
        return None
    role, printed = _ROLES[m[1].lower()], m[2].strip()
    if key == "currency" and role in _MONEY:
        return raw if raw == _money(printed)[1] else None
    if key != role or (len(lines) == 2 and _ROLE_LINE.fullmatch(lines[1].strip())):
        return None
    if raw == printed:
        return _value(key, raw)
    if key in _MONEY and re.search(r"(?<![\d.,])" + re.escape(raw) + r"(?![\d.,])", printed):
        value = _money(printed)[0]
        return value if value is not None and _money(raw)[0] == value else None
    return None


def _ground(facts, pages, record, blocked):
    """Atomic gate: all claims must pass before a single field is changed."""
    if not isinstance(facts, list) or len(facts) > len(FIELDS):
        raise ValueError("Invalid fact list.")
    claims, currencies = {}, set()
    if record["fields"]["currency"] is not None:
        currencies.add(record["fields"]["currency"])
    for fact in facts:
        if not isinstance(fact, dict) or set(fact) != _FACT_KEYS:
            raise ValueError("Invalid fact schema.")
        key, n, quote, raw = (fact[k] for k in ("field", "page", "quote", "value"))
        if not (
            isinstance(key, str)
            and key in FIELDS
            and key not in claims
            and key not in blocked
            and type(n) is int
            and n in pages
            and isinstance(quote, str)
            and 0 < len(quote) <= 600
            and isinstance(raw, str)
            and 0 < len(raw) <= 240
        ):
            return None
        if not re.search(
            r"(?:^|(?<=[\r\n]))[^\S\r\n]*" + re.escape(quote) + r"[^\S\r\n]*(?:[\r\n]|$)", pages[n]
        ):
            return None
        value = _supported(key, raw, quote)
        old = record["fields"][key]
        if value is None or (old is not None and not _same_value(key, old, value)):
            return None
        m = _ROLE_LINE.fullmatch(" ".join(s.strip() for s in quote.splitlines()))
        if m is None:
            return None
        if key == "currency":
            currencies.add(value)
        elif key in _MONEY:
            if "currency" in blocked:
                return None
            if currency := _money(m[2])[1]:
                currencies.add(currency)
        if len(currencies) > 1:
            return None
        if old is None:
            # If rules withheld a standard label (e.g. a usage-detail subtotal),
            # it is not eligible for reclassification by the model.
            if m[1].lower() not in _EXTRA_ROLES:
                return None
            if _has_competing_role(key, value, pages, currencies):
                return None
        claims[key] = (value, {"page": n, "quote": quote, "method": "provider"})
    return claims


def _has_competing_role(key, value, pages, currencies):
    for text in pages.values():
        lines = text.splitlines()
        for i, line in enumerate(lines):
            s = line.strip()
            if s.rstrip(":").lower() in _EXTRA_ROLES and i + 1 < len(lines):
                s += " " + lines[i + 1].strip()
            m = _ROLE_LINE.fullmatch(s)
            if m and _EXTRA_ROLES.get(m[1].lower()) == key:
                if key in _MONEY and (code := _money(m[2])[1]):
                    currencies.add(code)
                    if len(currencies) > 1:
                        return True
                other = _value(key, m[2])
                if other is None or not _same_value(key, other, value):
                    return True
    return False


def _finish(record, status, requested, returned=None, *, count=0, added=0):
    fallback = status not in ("augmented", "corroborated")
    record["provider"] = {
        "status": status,
        "requested_model": requested,
        "model": returned,
        "fallback": fallback,
        "grounded_fields": count,
        "added_fields": added,
    }
    if status == "not_needed":
        record["method"] = "deterministic (no eligible model candidates)"
    elif fallback:
        record["method"] = f"deterministic (provider: {status})"
    else:
        record["method"] = f"deterministic + {status} by {returned or 'unreported model'}"
    return record


def _within_limits(pages):
    return bool(pages) and len(pages) <= MAX_PAGES and sum(map(len, pages.values())) <= MAX_CHARS


def _apply_claims(record, claims, requested, actual, *, empty_status="no_facts"):
    if claims is None:
        return _finish(record, "ungrounded", requested, actual)
    if not claims:
        return _finish(record, empty_status, requested, actual)
    added = 0
    for key, (value, evidence) in claims.items():
        if record["fields"][key] is None:
            record["fields"][key], record["evidence"][key] = value, evidence
            added += 1
    status = "augmented" if added else "corroborated"
    return _finish(record, status, requested, actual, count=len(claims), added=added)


class AzureEvidenceProvider:
    """Only IDs cross back from the hosted classifier. All evidence and normalization stay here."""

    def apply(self, record, pages, blocked=()):
        from . import azure_responses as azure

        actual = None
        if not _within_limits(pages):
            return _finish(record, "input_limit", azure.MODEL)
        try:
            options = selection.candidates(record, pages, blocked)
            if not options:
                return _finish(record, "not_needed", azure.MODEL)
            obj, actual = azure.respond_structured(**selection.hosted_request(options))
            facts = selection.selected_facts(obj, options)
            claims = _ground(facts, pages, record, blocked)
        except azure.AzureResponsesError as exc:
            return _finish(record, exc.status, azure.MODEL)
        except OSError:  # Missing packaged instructions, not a financial extraction failure.
            return _finish(record, "configuration_error", azure.MODEL)
        except (ValueError, TypeError, KeyError):
            return _finish(record, "invalid_response", azure.MODEL, actual)
        return _apply_claims(record, claims, azure.MODEL, actual, empty_status="abstained")


class GroundedProvider:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        strategy: str = "spans",
        transport: httpx.BaseTransport | None = None,
    ):
        url = urlsplit(base_url)
        if (
            not _MODEL.fullmatch(model)
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or any(c.isspace() or ord(c) < 32 or c == "\\" for c in base_url)
            or url.query
            or url.fragment
            or url.path.rstrip("/") not in ("", "/v1")
        ):
            raise ValueError("Invalid provider configuration.")
        local = url.scheme == "http" and url.netloc == "127.0.0.1:11434"
        if strategy not in {"spans", "evidence_ids"} or (strategy == "evidence_ids" and not local):
            raise ValueError("Evidence selection requires the local inference endpoint.")
        self.strategy = strategy
        if not local:
            if url.scheme != "https" or not api_key or not api_key.strip():
                raise ValueError("Use authenticated HTTPS or the explicitly configured local Ollama origin.")
            if not api_key.isascii() or any(not c.isprintable() or c.isspace() for c in api_key):
                raise ValueError("Invalid provider credential format.")
        self.url = f"{url.scheme}://{url.netloc}/v1/chat/completions"
        self.model = model
        self._headers = {} if local else {"Authorization": f"Bearer {api_key}"}
        self._transport = transport

    def apply(self, record, pages: dict[int, str] | None, blocked=()):
        """Augment one bounded record, preserving deterministic facts on any failure."""
        actual = None

        def finish(status, **kwargs):
            return _finish(record, status, self.model, actual, **kwargs)

        if pages is None or not _within_limits(pages):
            return finish("input_limit")
        try:
            system = _PROMPT.read_text(encoding="utf-8")
            payload = {
                "model": self.model,
                "temperature": 0,
                "max_tokens": 1024,
                "stream": False,
                "response_format": _FORMAT,
                "messages": [
                    {"role": "system", "content": system},
                    {
                        "role": "user",
                        "content": json.dumps(
                            [{"page": n, "text": t} for n, t in pages.items()], ensure_ascii=False
                        ),
                    },
                ],
            }
            options = None
            if self.strategy == "evidence_ids":
                options = selection.candidates(record, pages, blocked)
                if not options:
                    return finish("not_needed")
                payload.update(selection.request_body(options))
            with (
                httpx.Client(
                    timeout=httpx.Timeout(24 if options is not None else 90, connect=4),
                    trust_env=False,
                    follow_redirects=False,
                    transport=self._transport,
                ) as client,
                client.stream("POST", self.url, headers=self._headers, json=payload) as res,
            ):
                if res.status_code != 200:
                    return finish("unavailable")
                body = bytearray()
                for chunk in res.iter_bytes(chunk_size=8192):
                    if len(body) + len(chunk) > _MAX_RESPONSE:
                        return finish("invalid_response")
                    body.extend(chunk)
            reply = json.loads(body, object_pairs_hook=_unique)
            name = reply.get("model")
            actual = name if isinstance(name, str) and _MODEL.fullmatch(name) else None
            choice = reply["choices"][0]
            msg = choice["message"]
            if msg.get("refusal") or choice.get("finish_reason") == "content_filter":
                return finish("refused")
            if choice.get("finish_reason") not in (None, "stop"):
                return finish("invalid_response")
            obj = json.loads(msg["content"], object_pairs_hook=_unique)
            if options is not None:
                facts = selection.selected_facts(obj, options)
            elif isinstance(obj, dict) and set(obj) == {"facts"}:
                facts = obj["facts"]
            else:
                return finish("invalid_response")
            claims = _ground(facts, pages, record, blocked)
        except httpx.TimeoutException:
            return finish("timeout")
        except (httpx.HTTPError, httpx.InvalidURL, OSError):
            return finish("unavailable")
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
            return finish("invalid_response")
        return _apply_claims(record, claims, self.model, actual)


class _InvalidConfiguration:
    def apply(self, record, pages, blocked):
        return _finish(record, "configuration_error", None)


def configured_provider() -> AzureEvidenceProvider | GroundedProvider | _InvalidConfiguration | None:
    """Only read service-specific credentials after opt-in; no SDK defaults or .env loading."""
    if os.getenv("LEDGERLENS_LLM_ENABLED", "").lower() not in ("1", "true"):
        return None
    provider = os.getenv("LEDGERLENS_LLM_PROVIDER")
    if provider == "azure-responses":
        from .azure_responses import AzureResponsesError, configured_key_path

        try:
            configured_key_path()  # Check exact binding now, open the secret only if inference is needed.
        except AzureResponsesError:
            return _InvalidConfiguration()
        return AzureEvidenceProvider()
    if provider is not None or "LEDGERLENS_AZURE_KEY_FILE" in os.environ:
        return _InvalidConfiguration()  # Incomplete opt-in must never drop into the legacy spans adapter.
    origin = os.getenv("LEDGERLENS_LLM_BASE_URL", "")
    key = os.getenv("LEDGERLENS_LLM_API_KEY") if origin.startswith("https://") else None
    try:
        return GroundedProvider(
            origin,
            os.getenv("LEDGERLENS_LLM_MODEL", ""),
            api_key=key,
            strategy=os.getenv("LEDGERLENS_LLM_STRATEGY", "spans"),
        )
    except ValueError:
        return _InvalidConfiguration()
