"""Local evidence candidates. The loopback model and hosted selector use separate projections."""

import json
from dataclasses import dataclass
from pathlib import Path

PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "evidence-selection-v1.txt"
HOSTED_PROMPT = PROMPT.with_name("azure-field-roles-v1.txt")


@dataclass(frozen=True)
class Candidate:
    fact: dict  # Local only: value, page and literal quote.
    label: str  # Canonical label from the closed _EXTRA_ROLES vocabulary.


def candidates(record, pages, blocked):
    from .provider import _EXTRA_ROLES, _ROLE_LINE, _ground

    options, seen = {}, set()
    for number, text in pages.items():
        lines = text.splitlines(keepends=True)
        for idx, line in enumerate(lines):
            quote = line.strip()
            if quote.rstrip(":").lower() in _EXTRA_ROLES and idx + 1 < len(lines):
                quote = (line + lines[idx + 1]).strip()  # Preserve the source separator, including CRLF.
            match = _ROLE_LINE.fullmatch(" ".join(s.strip() for s in quote.splitlines()))
            if not match:
                continue
            label = match[1].lower()
            key = _EXTRA_ROLES.get(label)
            if not key or key in seen or key in blocked or record["fields"].get(key) is not None:
                continue
            fact = {"field": key, "page": number, "quote": quote, "value": match[2].strip()}
            if _ground([fact], pages, record, blocked):
                options[f"c{len(options) + 1}"] = Candidate(fact, label)
                seen.add(key)
    return options


def _schema(options):
    return {
        "type": "object",
        "required": ["selected"],
        "additionalProperties": False,
        "properties": {
            "selected": {
                "type": "array",
                "items": {"type": "string", "enum": list(options)},
            }
        },
    }


def hosted_request(options):
    # Positive projection. No document strings, page numbers, hashes, lengths or value prefixes.
    cards = [
        {
            "id": ident,
            "field": c.fact["field"],
            "label": c.label,
            "layout": "next_line" if len(c.fact["quote"].splitlines()) == 2 else "same_line",
        }
        for ident, c in options.items()
    ]
    return {
        "instructions": HOSTED_PROMPT.read_text(encoding="utf-8"),
        "input_text": json.dumps({"candidates": cards}),
        "name": "invoice_field_roles_v1",
        "schema": _schema(options),
        "max_output_tokens": 160,
    }


def request_body(options):
    """Literal evidence: only for the existing loopback-only strategy."""
    items = [{"id": k, **v.fact} for k, v in options.items()]
    schema = _schema(options)
    schema["properties"]["selected"]["maxItems"] = len(options)
    return {
        "max_tokens": 160,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "evidence_selection_v1", "strict": True, "schema": schema},
        },
        "messages": [
            {"role": "system", "content": PROMPT.read_text(encoding="utf-8")},
            {"role": "user", "content": json.dumps({"candidates": items}, ensure_ascii=False)},
        ],
    }


def selected_facts(obj, options):
    if not isinstance(obj, dict) or set(obj) != {"selected"} or not isinstance(obj["selected"], list):
        raise ValueError("Invalid evidence selection.")
    selected = obj["selected"]
    if (
        len(selected) > len(options)
        or any(not isinstance(k, str) or k not in options for k in selected)
        or len(set(selected)) != len(selected)
    ):
        raise ValueError("Invalid or duplicate evidence IDs.")
    return [options[k].fact for k in selected]
