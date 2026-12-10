import json

import httpx
import pytest

from ledgerlens.finance import extract_invoices
from ledgerlens.provider import configured_provider


def test_local_selector_returns_only_fields_tied_to_a_printed_candidate(monkeypatch):
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "1")
    monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LEDGERLENS_LLM_MODEL", "ledgerlens-qwen-local")
    monkeypatch.setenv("LEDGERLENS_LLM_STRATEGY", "evidence_ids")
    local = configured_provider()
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body["response_format"]["json_schema"]["name"] == "evidence_selection_v1"
        assert "authorization" not in request.headers and len(body["messages"]) == 2
        options = json.loads(body["messages"][1]["content"])["candidates"]
        assert len(options) == 1
        assert options[0]["quote"] == "Issued by: Fable Signal Cooperative"
        assert "internal narration" not in body["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "model": "ledgerlens-qwen-local",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps({"selected": [options[0]["id"]]})},
                    }
                ],
            },
        )

    local._transport = httpx.MockTransport(respond)
    page = {
        "number": 1,
        "text": "FICTIONAL INVOICE\nInvoice No: QA-44\nIssued by: Fable Signal Cooperative\ninternal narration\nTotal: EUR 8.10",
    }
    (record,) = extract_invoices([page], provider=local)
    assert calls and record["fields"]["supplier_name"] == "Fable Signal Cooperative"
    assert record["provider"]["status"] == "augmented" and record["provider"]["added_fields"] == 1
    assert record["evidence"]["supplier_name"]["quote"] in page["text"]
    assert record["fields"]["total"] == "8.10" and record["fields"]["tax"] is None


@pytest.mark.parametrize("selection", [["unknown"], ["c1", "c1"], [], ["c1", "invented"], [False]])
def test_local_selector_abstains_on_bad_or_empty_selection(monkeypatch, selection):
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "1")
    monkeypatch.setenv("LEDGERLENS_LLM_STRATEGY", "evidence_ids")
    monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LEDGERLENS_LLM_MODEL", "unit-local")
    local = configured_provider()
    local._transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            json={
                "model": "unit-local",
                "choices": [
                    {"finish_reason": "stop", "message": {"content": json.dumps({"selected": selection})}}
                ],
            },
        )
    )
    (r,) = extract_invoices(
        [{"number": 1, "text": "Invoice No: QA-9\nIssued by: West Fictional Ltd"}], provider=local
    )
    assert r["fields"]["supplier_name"] is None and r["provider"]["fallback"]


def test_conflicting_or_resolved_candidates_do_not_call_the_model(monkeypatch):
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "1")
    monkeypatch.setenv("LEDGERLENS_LLM_STRATEGY", "evidence_ids")
    monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("LEDGERLENS_LLM_MODEL", "unit-local")
    local = configured_provider()
    local._transport = httpx.MockTransport(lambda _: pytest.fail("Unnecessary LLM call"))
    for text in [
        "Invoice No: QA-9\nIssued by: A Fictional Co\nIssued by: B Fictional Co",
        "Invoice No: QA-9\nSupplier: Known Example Ltd",
    ]:
        (r,) = extract_invoices([{"number": 1, "text": text}], provider=local)
        assert r["provider"]["status"] == "not_needed"
