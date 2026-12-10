"""Pure review rules: never change the extracted facts or accept float rounding."""

from copy import deepcopy

import pytest


def invoice(**changes):
    return dict(
        {
            "supplier_name": "Paper Co",
            "customer_name": "Oak Co",
            "invoice_number": "0001",
            "invoice_date": "2024-02-29",
            "subtotal": "100.00",
            "tax": "0.01",
            "total": "100.01",
            "currency": "USD",
            "due_date": None,
        },
        **changes,
    )


def issues(fields, items=()):
    from ledgerlens.finance import validate

    result = validate(fields, items)
    assert all(
        isinstance(x, dict) and {"code", "field", "message"} <= x.keys() and x["message"] for x in result
    )
    return {(x["code"], x["field"]) for x in result}


def test_missing_is_not_zero_and_due_date_is_optional():
    assert issues(invoice()) == set()
    blank = invoice(tax=None, invoice_number=" ", customer_name=None)
    assert issues(blank) == {("missing_field", k) for k in ["tax", "invoice_number", "customer_name"]}
    assert blank["tax"] is None
    assert issues(invoice(subtotal="0.00", tax="0", total="0.00")) == set()


@pytest.mark.parametrize(
    ("currency", "subtotal", "tax", "total"),
    [
        ("USD", "0.10", "0.20", "0.30"),
        ("JPY", "859", "71", "930"),
        ("KWD", "1.001", "0.012", "1.013"),
        ("CLF", "2.0001", "0.0100", "2.0101"),
        ("EUR", "-5.07", "-1.01", "-6.08"),
    ],
)
def test_arithmetic_is_exact_at_the_currency_minor_unit(currency, subtotal, tax, total):
    from decimal import Decimal

    f = invoice(currency=currency, subtotal=subtotal, tax=tax, total=total)
    assert issues(f) == set()
    f["total"] = str(Decimal(total) + Decimal(1).scaleb(Decimal(total).as_tuple().exponent))
    assert issues(f) == {("total_mismatch", "total")}


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "3e8", "1,2.3", "$3.50", True, "3" * 60])
def test_invalid_amount_is_not_used_in_arithmetic(bad):
    assert issues(invoice(subtotal=bad)) == {("invalid_amount", "subtotal")}


def test_unknown_currency_and_invalid_dates_do_not_trigger_spurious_arithmetic():
    assert issues(invoice(currency="ZZZ", total="9999.00", invoice_date="2023-02-29")) == {
        ("invalid_currency", "currency"),
        ("invalid_date", "invoice_date"),
    }
    assert issues(invoice(due_date="2024-02-28")) == {("date_order", "due_date")}
    assert issues(invoice(currency="JPY", total="100.01", tax="0")) == {("currency_precision", "total")}


def test_line_extensions_round_half_up_then_sum_printed_amounts_without_mutation():
    fields = invoice(currency="KWD", subtotal="1.001", tax="0", total="1.001")
    lines = [{"description": "Consult", "quantity": "0.5", "unit_price": "2.001", "amount": "1.001"}]
    assert issues(fields, lines) == set()
    lines[0]["amount"] = "1.002"
    copy = deepcopy(lines)
    assert issues(fields, lines) == {
        ("line_total_mismatch", "line_items[0].amount"),
        ("line_sum_mismatch", "subtotal"),
    }
    assert lines == copy


def test_mixed_currency_items_never_drive_cross_currency_arithmetic():
    fields = invoice(currency="USD", subtotal="8", tax="0", total="8")
    items = [{"description": "Fee", "quantity": "5", "unit_price": "9", "amount": "11", "currency": "EUR"}]
    assert issues(fields, items) == {("currency_mismatch", "line_items[0].currency")}


def test_missing_line_amount_not_recomputed_and_incomplete_sum_not_compared():
    items = [
        {"description": "Service", "amount": "6"},
        {"description": "Other", "quantity": "1", "unit_price": "2", "amount": None},
    ]
    assert issues(invoice(), items) == {("missing_field", "line_items[1].amount")}
