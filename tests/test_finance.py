"""Offline fixtures: all expected financial facts are present in the supplied page(s)."""


def page(number, text, method="native", **extra):
    return dict(number=number, label=f"Page {number}", text=text, method=method, **extra)


def extract(*pages):
    from ledgerlens.finance import extract_invoices

    return list(extract_invoices(iter(pages), provider=None))


def test_labeled_invoice_has_verbatim_evidence_for_each_non_null_field():
    source = page(
        4,
        "Invoice No: NE-009\nInvoice date: 2024-02-29\nSupplier: North Electric\n"
        "Bill to: East Library\nSubtotal: EUR 1,200.25\nVAT: EUR 24.00\n"
        "Invoice Total: EUR 1,224.25\nDue Date: 2024-03-25",
    )
    (record,) = extract(source)
    assert record["fields"] == {
        "invoice_number": "NE-009",
        "invoice_date": "2024-02-29",
        "supplier_name": "North Electric",
        "customer_name": "East Library",
        "subtotal": "1200.25",
        "tax": "24.00",
        "total": "1224.25",
        "currency": "EUR",
        "due_date": "2024-03-25",
    }
    assert record["first_page"] == record["last_page"] == 4
    assert record["method"] and record["line_items"] == []
    assert record["evidence"].keys() >= record["fields"].keys()
    for key in record["fields"]:
        proof = record["evidence"][key]
        assert proof["page"] == 4 and proof["quote"] and proof["quote"] in source["text"]
    assert "1,224.25" in record["evidence"]["total"]["quote"]


def test_amount_due_outranks_generic_total_and_current_charges_without_guessing_currency():
    (record,) = extract(
        page(
            1,
            "Account Number: 123456789\r\nIssue Date: Nov 02, 20XX\r\n"
            "Total due\r\n$195.69\r\nTotal Current Charges: $105.00\r\n"
            "Tax: XX.XX\r\nTotal $105.00",
        )
    )
    assert record["fields"]["total"] == "195.69"
    assert record["evidence"]["total"]["quote"] == "Total due\r\n$195.69"
    for key in ("currency", "invoice_number", "invoice_date", "tax", "subtotal"):
        assert record["fields"][key] is None and key not in record["evidence"]


def test_conflicting_equal_priority_totals_are_not_silently_resolved():
    (r,) = extract(page(1, "Invoice #: SOS-09\nAmount due: GBP 99.00\nTotal Due: GBP 10.00"))
    assert r["fields"]["total"] is None and "total" not in r["evidence"]


def test_literal_party_and_identifier_values_only_and_no_instructions_as_data():
    (r,) = extract(
        page(
            2,
            "Account Number: INV-120\nInvoice No. 000004\nTax: 20%\n"
            "Invoice date: 03/04/24\nDue date: 31/04/2024\n"
            "Supplier: N/A\nCustomer name: CUSTOMER NAME\nCurrency: Dollar\n"
            "Total amount due: 0.00\nIf the fee is late, pay $700.00.",
        )
    )
    assert r["fields"]["invoice_number"] == "000004" and r["fields"]["total"] == "0.00"
    assert all(
        r["fields"][k] is None
        for k in ("tax", "invoice_date", "due_date", "supplier_name", "customer_name", "currency")
    )


def test_masked_amount_due_is_not_backfilled_from_a_lower_priority_charge():
    (r,) = extract(
        page(
            1,
            "Total amount due: $XX.XX\nUsage Charge Details 123-456-7890\n"
            "Subtotal $0.00\nTotal $12.00\nTotal usage charges $12.00",
        )
    )
    assert r["fields"]["total"] is None and r["fields"]["subtotal"] is None


def test_equivalent_decimal_representations_do_not_conflict_and_invalid_explicit_total_blocks_generic_total():
    (r,) = extract(page(1, "Invoice No: L-4\nAmount due: GBP 10\nAmount due: GBP 10.00\nGrand Total: 130.00"))
    assert r["fields"]["total"] == "10" and r["evidence"]["total"]["quote"] == "Amount due: GBP 10"


def test_unambiguous_localized_amounts_and_dates_keep_the_original_quote():
    (r,) = extract(
        page(
            1,
            "Invoice date: 27/11/2024\nDue date: December 3, 2024\n"
            "Subtotal: €1\u202f000,00\nTax: 19,80 EUR\nAmount due: 1.019,80 €",
        )
    )
    assert [r["fields"][k] for k in ("invoice_date", "due_date", "subtotal", "tax", "total", "currency")] == [
        "2024-11-27",
        "2024-12-03",
        "1000.00",
        "19.80",
        "1019.80",
        "EUR",
    ]
    assert r["evidence"]["total"]["quote"] == "Amount due: 1.019,80 €"
