"""Tabular inputs use their real sheet, row and cell coordinates."""

from ledgerlens.finance import extract_invoices


def block(number, start, rows, sheet="Register"):
    return {
        "number": number,
        "method": "sheet",
        "row_start": start,
        "sheet": sheet,
        "rows": rows,
        "text": "\n".join("\t".join(r) for r in rows),
    }


def test_register_header_persists_across_blocks_but_not_sheets():
    pages = [
        block(1, 7, [["Vendor", "invoice_number", "currency", "total"], ["Oak Co", "0007", "JPY", "1234"]]),
        block(2, 9, [["Fir Co", "0008", "KWD", "12.345"]]),
        block(3, 1, [["Notes", "0009", "USD", "999.99"]], "Instructions"),
    ]
    r1, r2 = extract_invoices(iter(pages), provider=None)
    assert r1["fields"]["invoice_number"] == "0007" and r2["fields"]["total"] == "12.345"
    for r, n, row in [(r1, 1, 8), (r2, 2, 9)]:
        e = r["evidence"]["total"]
        assert (e["page"], e["sheet"], e["cell"], e["quote"]) == (
            n,
            "Register",
            f"D{row}",
            r["fields"]["total"],
        )
        assert r["first_page"] == r["last_page"] == n


def test_key_value_and_line_item_rows_capture_cells_not_synthesized_values():
    (r,) = extract_invoices(
        [
            block(
                5,
                10,
                [
                    ["Invoice No.", "X-999"],
                    ["Net Amount", "10.00"],
                    ["Amount due", "EUR 11.00"],
                    ["Description", "Qty", "Unit cost", "Line total"],
                    ["Support", "2", "5.00", "10.00"],
                    ["Parts", "", "", "0.00"],
                ],
            )
        ],
        provider=None,
    )
    assert r["fields"]["tax"] is None and r["fields"]["subtotal"] == "10.00"
    assert r["evidence"]["total"]["cell"] == "B12"
    support, parts = r["line_items"]
    assert (
        support["evidence"]["description"]["cell"] == "A14" and support["evidence"]["amount"]["cell"] == "D14"
    )
    assert parts["quantity"] is None and parts["unit_price"] is None and parts["amount"] == "0.00"


def test_csv_line_register_groups_only_same_invoice_items():
    rows = [
        [
            "Invoice No",
            "Supplier",
            "Description",
            "Qty",
            "Unit price",
            "Line total",
            "Invoice total",
            "Currency",
        ],
        ["P-1", "Oak Co", "Ink", "1", "3.00", "3.00", "8.00", "USD"],
        ["P-1", "Oak Co", "Roll", "1", "5.00", "5.00", "8.00", "USD"],
        ["P-2", "Bay Co", "Box", "8", "1.00", "8.00", "8.00", "USD"],
    ]
    a, b = extract_invoices(
        [{"number": 1, "method": "csv", "row_start": 1, "rows": rows, "text": ""}], provider=None
    )
    assert [i["description"] for i in a["line_items"]] == ["Ink", "Roll"]
    assert [i["description"] for i in b["line_items"]] == ["Box"]
    assert a["fields"]["invoice_number"] == "P-1" and b["fields"]["supplier_name"] == "Bay Co"


def test_spreadsheet_midnight_timestamp_is_a_date_not_an_invented_timezone():
    (r,) = extract_invoices(
        [block(1, 1, [["Invoice No", "Invoice date", "Amount due"], ["K-9", "2025-07-16T00:00:00", "8"]])],
        provider=None,
    )
    assert r["fields"]["invoice_date"] == "2025-07-16"
    assert r["evidence"]["invoice_date"]["quote"] == "2025-07-16T00:00:00"
