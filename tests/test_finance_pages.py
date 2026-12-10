"""Record boundaries and printed line items, including native/OCR continuations."""

from ledgerlens.finance import extract_invoices


def test_groups_by_invoice_identity_not_physical_page_or_account():
    pages = [
        {
            "number": 6,
            "method": "native",
            "text": "INVOICE\nInvoice #: AB-01\nSupplier: Paper Co\nAccount Number: A-99",
        },
        {"number": 7, "method": "ocr", "text": "INVOICE\nInvoice #: AB-01\nTotal: GBP 8.02"},
        {
            "number": 8,
            "method": "native",
            "text": "INVOICE\nSupplier: Ink Co\nInvoice #: AB-02\nTotal: GBP 6.00\n"
            "INVOICE\nSupplier: Pencil Co\nInvoice #: AB-03\nAmount due: GBP 0.00",
        },
    ]
    records = list(extract_invoices(iter(pages), provider=None))
    assert [
        (
            r["first_page"],
            r["last_page"],
            r["fields"]["invoice_number"],
            r["fields"]["supplier_name"],
            r["fields"]["total"],
        )
        for r in records
    ] == [
        (6, 7, "AB-01", "Paper Co", "8.02"),
        (8, 8, "AB-02", "Ink Co", "6.00"),
        (8, 8, "AB-03", "Pencil Co", "0.00"),
    ]
    assert records[0]["evidence"]["total"]["page"] == 7


def test_item_table_on_continuation_page_has_exact_evidence_and_printed_amount():
    pages = [
        {"number": 1, "text": "Invoice number: N-8\nBill to: East High"},
        {
            "number": 2,
            "text": "Details (continued)\nDescription | Qty | Unit Price | Amount\n"
            "Service call | 2 | 5.50 | 12.00\nAccount credit | 1 | (0.50) | (0.50)\n"
            "Subtotal: 11.50\nTax: 0\nTotal: GBP 11.50",
        },
    ]
    (r,) = extract_invoices(pages, provider=None)
    first, credit = r["line_items"]
    assert (first["description"], first["quantity"], first["unit_price"], first["amount"]) == (
        "Service call",
        "2",
        "5.50",
        "12.00",
    )
    assert credit["unit_price"] == credit["amount"] == "-0.50"
    for item in (first, credit):
        for key in ("description", "quantity", "unit_price", "amount"):
            proof = item["evidence"][key]
            assert proof["page"] == 2 and proof["quote"] in pages[1]["text"]
    assert r["last_page"] == 2


def test_numbered_service_charges_ignore_summary_priors_and_promotional_text():
    (r,) = extract_invoices(
        [
            {
                "number": 2,
                "text": "Account Number: 44901\nTotal amount due: $32.00\n"
                "Monthly charges Apr 01 - Apr 30\n1. Network service $35.00\n2. Paperless billing\ncredit\n-$3.00\n"
                "Total for Wireless $32.00\nNews you can use\n1. Save up to $40.00\n"
                "Wireless Services provided by Example Mobility, LLC.",
            }
        ],
        provider=None,
    )
    assert r["fields"]["supplier_name"] == "Example Mobility, LLC"
    assert r["fields"]["invoice_number"] is None
    assert [(i["description"], i["amount"]) for i in r["line_items"]] == [
        ("Network service", "35.00"),
        ("Paperless billing credit", "-3.00"),
    ]
    assert all(i["quantity"] is None and i["unit_price"] is None for i in r["line_items"])


def test_fresh_heading_after_finished_unnumbered_receipt_starts_new_record():
    r1, r2 = extract_invoices(
        [
            {
                "number": 1,
                "text": "RECEIPT\nVendor: A Co\nTotal: GBP 1.00\n"
                "INVOICE\nInvoice No: B-1\nVendor: B Co\nAmount due: GBP 7.99",
            }
        ],
        provider=None,
    )
    assert (r1["fields"]["invoice_number"], r1["fields"]["total"]) == (None, "1.00")
    assert (r2["fields"]["invoice_number"], r2["fields"]["supplier_name"]) == ("B-1", "B Co")


def test_invoice_currency_is_preserved_and_a_foreign_currency_line_is_flagged_not_multiplied():
    from ledgerlens.finance import validate

    (r,) = extract_invoices(
        [
            {
                "number": 1,
                "text": "Invoice #404\nSupplier: Customer Care Supplies\nCurrency: USD\n"
                "Description | Qty | Unit Price | Amount\nService | 3 | EUR 7.00 | USD 20.00\n"
                "Subtotal: USD 20.00\nTax: USD 0.00\nTotal: USD 20.00",
            }
        ],
        provider=None,
    )
    assert r["fields"]["invoice_number"] == "404" and r["fields"]["supplier_name"] == "Customer Care Supplies"
    assert r["fields"]["currency"] == "USD"
    codes = {x["code"] for x in validate(r["fields"], r["line_items"])}
    assert "currency_mismatch" in codes and "line_total_mismatch" not in codes


def test_same_invoice_id_used_by_two_different_issuers_does_not_merge_records():
    pages = [
        {"number": 1, "text": "INVOICE\nInvoice #: 0008\nSupplier: Oak Co\nTotal: EUR 25"},
        {"number": 2, "text": "INVOICE\nInvoice #: 0008\nSupplier: Fir Co\nTotal: EUR 30"},
    ]
    a, b = extract_invoices(pages, provider=None)
    assert (a["fields"]["supplier_name"], a["fields"]["total"]) == ("Oak Co", "25")
    assert (b["fields"]["supplier_name"], b["fields"]["total"]) == ("Fir Co", "30")


def test_ocr_blank_line_does_not_separate_the_remittance_payee_from_its_account_label():
    source = "Account number: 00123\n\nNORTH MOBILE\nPO Box 100\nCity, ST 00000"
    (r,) = extract_invoices([{"number": 1, "method": "ocr", "text": source}], provider=None)
    assert r["fields"]["supplier_name"] == "NORTH MOBILE"
    assert r["evidence"]["supplier_name"] == {"page": 1, "quote": "NORTH MOBILE"}
