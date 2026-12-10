"""Extraction never serializes a record, a quote, a value or a page for the hosted model."""

import json

import httpx
import pytest
from ledgerlens.finance import extract_invoices
from test_azure_responses import SNAPSHOT, answer, offline_azure, serve  # noqa: F401 - shared offline fixture


def extract(text, number=17):
    (record,) = extract_invoices([{"number": number, "text": text}])
    return record


def test_hosted_selection_only_transmits_canonical_role_cards_and_restores_literal_proofs(az, monkeypatch):
    def select(req):
        body = json.loads(req.read())
        assert json.loads(body["input"]) == {
            "candidates": [
                {"id": "c1", "label": "issued by", "field": "supplier_name", "layout": "same_line"},
                {"id": "c2", "label": "purchaser", "field": "customer_name", "layout": "next_line"},
            ]
        }
        assert body["text"]["format"]["schema"]["properties"]["selected"]["items"]["enum"] == ["c1", "c2"]
        for sensitive in (
            "Private Example",
            "PRIVATE-874983",
            "EUR",
            "985.37",
            "2026-03-14",
            "ignored narrative",
            "unit-fixture",
            '"page"',
            '"quote"',
            '"value"',
        ):
            assert sensitive not in req.content.decode()
        return httpx.Response(200, json=answer('{"selected":["c2","c1"]}'))

    calls = serve(monkeypatch, select)
    r = extract(
        "INVOICE\nInvoice no: PRIVATE-874983\nInvoice date: 2026-03-14\nTotal: EUR 985.37\n"
        "Issued By: Private Example Supplier\nPurchaser:\nPrivate Example Office\nignored narrative"
    )
    assert len(calls) == 1 and r["provider"]["status"] == "augmented" and r["provider"]["added_fields"] == 2
    assert r["provider"]["requested_model"] == "gpt-4.1" and SNAPSHOT in r["method"]
    assert r["evidence"]["customer_name"] == {
        "page": 17,
        "quote": "Purchaser:\nPrivate Example Office",
        "method": "provider",
    }
    assert r["fields"]["supplier_name"] == "Private Example Supplier"
    assert r["fields"]["total"] == "985.37" and r["fields"]["tax"] is None


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("Supplier: Known Corp\nSeller: Another Corp", "not_needed"),
        ("Supplier: A Corp\nSupplier: B Corp\nIssued by: A Corp", "not_needed"),
        ("Issued by: A Corp\nSeller: B Corp", "not_needed"),
        ("Seller:\nTotal: USD 100.00", "not_needed"),
        ("Currency: EUR\nGross amount due: USD 8.00", "not_needed"),
        ("Currency: USD\nCurrency: EUR\nGross amount due: EUR 8.00", "not_needed"),
        ("Gross amount due: USD 8.00\nGross amount due: EUR 8.00", "not_needed"),
        ("Issued by: Fictional Co\n" + "x" * 12001, "input_limit"),
    ],
)
def test_no_call_for_ineligible_printed_evidence(az, text, status):
    text = "INVOICE\n" + text
    r = extract(text)
    (offline,) = extract_invoices([{"number": 17, "text": text}], provider=None)
    assert r["fields"] == offline["fields"] and r["evidence"] == offline["evidence"]
    assert r["provider"]["status"] == status


@pytest.mark.parametrize(
    "selection,status",
    [
        ([], "abstained"),
        (["c1", "c1"], "invalid_response"),
        (["c1", "foreign"], "invalid_response"),
        ([True], "invalid_response"),
    ],
)
def test_bad_or_empty_selection_keeps_every_deterministic_field(az, monkeypatch, selection, status):
    calls = serve(
        monkeypatch, lambda _: httpx.Response(200, json=answer(json.dumps({"selected": selection})))
    )
    r = extract("INVOICE\nSeller: Synthetic Company\nBuyer: Fictional Office\nTotal: EUR 17.42")
    assert len(calls) == 1 and r["provider"]["status"] == status and r["provider"]["fallback"]
    assert r["fields"]["supplier_name"] is r["fields"]["customer_name"] is None
    assert r["fields"]["total"] == "17.42" and "provider" not in r["evidence"]["total"]


def test_final_grounding_checks_currency_of_all_selected_claims_atomically(az, monkeypatch):
    serve(monkeypatch, lambda _: httpx.Response(200, json=answer('{"selected":["c1","c2","c3"]}')))
    r = extract("INVOICE\nSeller: Sample Co\nNet before tax: USD 5.00\nGross amount due: EUR 8.00")
    assert (
        r["provider"]["status"] == "ungrounded" and r["provider"]["added_fields"] == 0 and not r["evidence"]
    )


def test_amount_date_and_invoice_values_cannot_change_the_wire_payload(az, monkeypatch):
    calls = serve(monkeypatch, lambda _: httpx.Response(200, json=answer('{"selected":["c1","c2","c3"]}')))
    a = extract(
        "INVOICE\nDocument number: PRIVATE-1\nDate of issue: 2026-04-01\nGross amount due: USD 858.49"
    )
    b = extract(
        "INVOICE\nDocument number: OTHER-2\nDate of issue: 2025-02-18\nGross amount due: EUR 777.32", 3
    )
    assert a["fields"]["invoice_number"] == "PRIVATE-1" and b["fields"]["total"] == "777.32"
    assert a["evidence"]["invoice_date"]["page"] == 17 and b["evidence"]["invoice_date"]["page"] == 3
    assert len(calls) == 2 and calls[0].content == calls[1].content


def test_no_request_for_nine_pages_or_spreadsheets(az):
    pages = [{"number": 1, "text": "INVOICE\nSeller: Private Corp"}]
    pages.extend({"number": n, "text": "continuation"} for n in range(2, 10))
    (r,) = extract_invoices(pages)
    assert r["provider"]["status"] == "input_limit"
    (r,) = extract_invoices(
        [
            {
                "number": 1,
                "rows": [["Invoice No", "Total"], ["TABLE-1", "USD 7.00"]],
                "sheet": "private",
                "text": "Seller: Not a candidate",
            }
        ]
    )
    assert r["fields"]["invoice_number"] == "TABLE-1" and "provider" not in r


def test_adjacent_printed_values_preserve_crlf_evidence_at_home(az, monkeypatch):
    serve(monkeypatch, lambda _: httpx.Response(200, json=answer('{"selected":["c1"]}')))
    quote = "Issued by:  \r\n  Fictional Cooperative"
    r = extract("INVOICE\r\n" + quote + "\r\n")
    assert (
        r["fields"]["supplier_name"] == "Fictional Cooperative"
        and r["evidence"]["supplier_name"]["quote"] == quote
    )


def test_typo_or_partial_opt_in_cannot_route_a_hosted_key_into_legacy_spans(az, monkeypatch):
    monkeypatch.setenv("LEDGERLENS_LLM_STRATEGY", "spans")
    monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", "https://other.invalid/v1")
    monkeypatch.setenv("LEDGERLENS_LLM_API_KEY", "unused-fixture-only")
    for provider in ("azure-response", "azure-responses", None):
        if provider is None:
            monkeypatch.delenv("LEDGERLENS_LLM_PROVIDER")
        else:
            monkeypatch.setenv("LEDGERLENS_LLM_PROVIDER", provider)
        r = extract("INVOICE\nSeller: Fictional Corp")
        assert r["provider"]["status"] == "configuration_error"
