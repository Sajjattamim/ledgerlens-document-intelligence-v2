"""Metric denominators and failure semantics are part of the benchmark contract."""

import pytest
from test_evaluation_support import evaluation_path  # noqa: F401 - register module fixture


def inv(fields, items=None, review=False):
    return {
        "fields": fields,
        "line_items": items or [],
        "issues": ["issue"] if review else [],
        "review_reasons": ["known-error"] if review else [],
    }


def test_scores_reordered_invoices_and_does_not_convert_missing_money_to_zero():
    from evaluation.metrics import score_document, summarize_quality

    truth = [
        inv({"invoice_number": "A", "total": "1000.00", "tax": None}, review=True),
        inv({"invoice_number": "B", "total": "0.00", "supplier_name": "River Works"}),
    ]
    got = [
        inv({"invoice_number": "B", "total": None, "supplier_name": "RIVER  WORKS"}, review=True),
        inv({"invoice_number": "a", "total": "1,000.0", "tax": "0.00"}),
    ]
    quality = summarize_quality([score_document(truth, got)])
    assert quality["fields"]["correct"] == 4 and quality["fields"]["labeled"] == 6
    assert quality["fields"]["accuracy"] == pytest.approx(4 / 6)
    assert quality["absences"] == {
        "labeled": 1,
        "correct_abstentions": 0,
        "unsupported_values": 1,
        "no_record": 0,
        "abstention_rate": 0.0,
        "unsupported_rate": 1.0,
    }
    assert quality["by_field"]["total"]["correct"] == 1
    assert quality["review"]["false_positive"] == quality["review"]["false_negative"] == 1


def test_failed_document_gets_no_credit_even_for_all_null_labels():
    from evaluation.metrics import score_document, summarize_quality

    q = summarize_quality([score_document([{"fields": {"invoice_date": None, "total": None}}], [])])
    assert q["absences"]["no_record"] == 2 and q["absences"]["correct_abstentions"] == 0
    assert q["fields"]["accuracy"] == 0 and q["invoices"]["exact"] == 0
    assert q["fields"]["present_accuracy"] is None  # undefined, not 100%
    assert q["line_items"]["f1"] is None  # unlabeled carrier items are not negatives


def test_only_explicit_source_supported_supplier_alternatives_match():
    from evaluation.metrics import score_document, summarize_quality

    label = {
        "fields": {"supplier_name": "Example Services"},
        "accepted_alternatives": {"supplier_name": ["Example Services, LLC"]},
    }

    def correct(actual):
        return summarize_quality([score_document([label], [{"fields": {"supplier_name": actual}}])])[
            "fields"
        ]["correct"]

    assert correct("Example Services") == correct("EXAMPLE SERVICES, LLC") == 1
    assert correct("Example Services, Inc.") == 0


def test_unscored_fields_and_duplicate_predictions_and_item_multiplicity():
    from evaluation.metrics import score_document, summarize_quality

    item = {"description": "Service  A", "quantity": "1", "unit_price": "5.0", "amount": "5.00"}
    truth = [inv({"invoice_number": "001", "tax": None}, [item, item])]
    preds = [
        inv({"invoice_number": "001", "currency": "EUR"}, [item]),
        inv({"invoice_number": "001", "currency": "EUR"}, [item]),
    ]
    q = summarize_quality([score_document(truth, preds)])
    assert q["fields"]["correct"] == q["fields"]["labeled"] == 2
    assert q["invoices"]["extra"] == 1 and q["documents"]["exact"] == 0
    assert q["absences"]["abstention_rate"] == 1
    assert q["line_items"]["precision"] == q["line_items"]["recall"] == q["line_items"]["f1"] == 0.5


def test_invalid_and_fractional_cents_are_not_equal_and_no_fuzzy_id_coercion():
    from evaluation.metrics import score_document, summarize_quality

    labels = [inv({"invoice_number": "001", "subtotal": "8.00", "tax": None})]
    got = [inv({"invoice_number": "1", "subtotal": "8.001", "tax": "NaN"})]
    q = summarize_quality([score_document(labels, got)])
    assert q["fields"]["correct"] == 0
    assert q["absences"]["unsupported_values"] == 1


def test_latency_and_denominators_are_group_local():
    from evaluation.metrics import summarize_processing

    r = summarize_processing(
        [
            {"status": status, "elapsed_s": sec, "pages": 1}
            for status, sec in [("ok", 1), ("ok", 2), ("failed", 4), ("no_records", 9)]
        ]
    )
    assert r["success_rate"] == r["failure_rate"] == 0.5
    assert r["p50_s"] == 3 and r["p95_s"] == 9
    assert r["attempted"] == 4 and r["failed"] == 2
