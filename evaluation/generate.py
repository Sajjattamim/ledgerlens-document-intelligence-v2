"""Generate the small labeled, fictional corpus: python -m evaluation.generate --out DIR."""

import argparse
import csv
import io
import random
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import openpyxl
import xlwt
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from .common import FIELDS, HERE, MONEY, sha256, write_json

DEFAULT_SEED = 42117
BANNER = "SYNTHETIC - FICTIONAL BILLING EXAMPLE"
VENDORS = ("Copper Example Telecom", "Juniper Sample Networks", "Kite Demo Services")
BUYERS = ("Cedar Example Studio", "Sample Harbor Works", "Orchid Demo Office")
HEADERS = (
    "Invoice Number",
    "Invoice Date",
    "Supplier Name",
    "Customer Name",
    "Subtotal",
    "Tax",
    "Total",
    "Currency",
    "Due Date",
)
ALIASES = (
    "Invoice No",
    "Issue Date",
    "Supplier",
    "Bill To",
    "Net Amount",
    "Sales Tax",
    "Total Due",
    "Currency",
    "Due Date",
)


def money(value):
    return str(Decimal(value).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def invoice(rng, index):
    """The source of truth is generated *before* serialization, not from parser output."""
    items = []
    for description in ("Network service", "Access circuit"):
        quantity = rng.randint(1, 4)
        price = Decimal(rng.randint(350, 9700)) / 100
        items.append(
            {
                "description": description,
                "quantity": str(quantity),
                "unit_price": money(price),
                "amount": money(price * quantity),
            }
        )
    subtotal = sum(Decimal(item["amount"]) for item in items)
    tax = money(subtotal * Decimal("0.075"))
    issue = date(2025, 1, 2) + timedelta(days=rng.randrange(325))
    fields = dict(
        zip(
            FIELDS,
            (
                f"SYN-{index:03}-{rng.randrange(10000, 99999)}",
                issue.isoformat(),
                VENDORS[index % len(VENDORS)],
                BUYERS[index % len(BUYERS)],
                money(subtotal),
                tax,
                money(subtotal + Decimal(tax)),
                ("USD", "EUR", "GBP")[index % 3],
                (issue + timedelta(days=30)).isoformat(),
            ),
            strict=True,
        )
    )
    return {"fields": fields, "line_items": items, "review_reasons": []}


def sections(record, variant=False, title="INVOICE"):
    fields = record["fields"]
    names = dict(zip(FIELDS, ALIASES if variant else HEADERS, strict=True))

    def line(key):
        value = fields[key]
        if variant and key == "invoice_date":
            d = date.fromisoformat(value)
            month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][
                d.month - 1
            ]
            value = f"{d.day:02d} {month} {d.year}"
        return f"{names[key]}: {value}"

    header = [BANNER, title, ""] + [
        line(k) for k in (*FIELDS[:4], "currency", "due_date") if fields[k] is not None
    ]
    body = []
    if record["line_items"]:
        body = ["Description | Quantity | Unit Price | Amount"]
        for item in record["line_items"]:
            body.append(" | ".join(item.values()))
    body += ["", *(line(k) for k in ("subtotal", "tax", "total") if fields[k] is not None)]
    return header, body


def raster(lines, degraded=False):
    # Pillow's bundled typeface eliminates host-specific /usr/share/fonts dependencies.
    image = Image.new("L", (1240, 1550), 239 if degraded else 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=32)
    for i, line in enumerate(lines):
        draw.text((65, 72 + i * 57), line, font=font, fill=75 if degraded else 15)
    if degraded:
        image = image.rotate(1.4, resample=Image.Resampling.BILINEAR, fillcolor=239).filter(
            ImageFilter.GaussianBlur(0.8)
        )
    return image


def make_pdf(path, pages):
    canvas = Canvas(str(path), pagesize=(620, 775), invariant=1, pageCompression=1)
    canvas.setAuthor("LedgerLens synthetic fixture generator")
    canvas.setTitle(BANNER)
    for lines, as_image in pages:
        if as_image:
            with raster(lines) as im:
                canvas.drawImage(ImageReader(im), 0, 0, width=620, height=775)
        else:
            for i, line in enumerate(lines):
                canvas.setFont("Helvetica-Bold" if i < 2 else "Helvetica", 13 if i else 10)
                canvas.drawString(38, 738 - i * 24, line)
        canvas.showPage()
    canvas.save()


def make_visual(path, record, layout, variant=False):
    head, body = sections(record, variant, "RECEIPT" if layout == "receipt" else "INVOICE")
    pages = [head + [""] + body]
    if layout in {"hybrid", "continuation", "two-frame"}:
        pages = [head, [BANNER, "Service details (continued)", ""] + body]
    if path.suffix == ".pdf":
        make_pdf(
            path,
            [(lines, layout == "scan" or (layout == "hybrid" and n == 1)) for n, lines in enumerate(pages)],
        )
    else:
        frames = [raster(lines, degraded=layout == "low-contrast") for lines in pages]
        try:
            if path.suffix == ".tiff":
                frames[0].save(
                    path, format="TIFF", compression="tiff_deflate", save_all=True, append_images=frames[1:]
                )
            else:
                frames[0].save(path, quality=65)  # JPEG quality, ignored by PNG
        finally:
            for frame in frames:
                frame.close()


def cell_row(record):
    f = record["fields"]
    return [float(f[k]) if k in MONEY and f[k] is not None else f[k] for k in FIELDS] + [BANNER]


def stable_xlsx(book, path):
    # openpyxl stamps the core modification date *at save time* and zip members
    # inherit wall-clock mtimes. Neither is part of the fixture's content.
    buf = io.BytesIO()
    book.properties.creator = "LedgerLens"
    book.properties.created = datetime(2000, 1, 1)
    book.save(buf)
    with ZipFile(buf) as src, ZipFile(path, "w") as dst:
        for name in sorted(src.namelist()):
            data = src.read(name)
            if name == "docProps/core.xml":
                data = re.sub(
                    rb"(<dcterms:modified\b[^>]*>)[^<]*(</dcterms:modified>)",
                    rb"\g<1>2000-01-01T00:00:00Z\2",
                    data,
                )
            dst.writestr(ZipInfo(name, (2000, 1, 1, 0, 0, 0)), data, compress_type=ZIP_DEFLATED)


def make_table(path, records, semicolon=False):
    headers = [*HEADERS, "Memo"]
    rows = [cell_row(r) for r in records]
    if path.suffix == ".csv":
        with path.open("w", encoding="utf-8-sig" if semicolon else "utf-8", newline="") as file:
            writer = csv.writer(file, delimiter=";" if semicolon else ",", lineterminator="\n")
            writer.writerows([headers, *rows])
    elif path.suffix == ".xls":
        book = xlwt.Workbook(encoding="utf-8")
        sheet = book.add_sheet("Ledger")
        for i, row in enumerate([headers, *rows]):
            for j, value in enumerate(row):
                if value is not None:
                    sheet.write(i, j, value)
        book.save(str(path))
    else:
        book = openpyxl.Workbook()
        book.remove(book.active)
        for i, row in enumerate(rows):
            sheet = book.create_sheet(f"Register {i + 1}")
            sheet.append(headers)
            sheet.append(row)
            sheet.freeze_panes = "A2"
            for column in sheet[2]:
                sheet.column_dimensions[column.column_letter].width = max(16, len(str(column.value)) + 2)
                if isinstance(column.value, float):
                    column.number_format = "#,##0.00"
        if len(rows) == 1:
            book.create_sheet("Notes").append([BANNER, "Demonstration register, not a customer bill."])
        stable_xlsx(book, path)
        book.close()


def generate(out: Path, seed: int = DEFAULT_SEED) -> dict:
    out = Path(out)
    rng = random.Random(seed)
    docs = []

    def add(key, filename, layout, records, *, variant=False, truncate_from=None):
        path = out / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if truncate_from is not None:
            # Keep only the authentic signature/header, never an active payload.
            with (out / truncate_from).open("rb") as src:
                path.write_bytes(src.read(16))
        elif path.suffix in {".csv", ".xls", ".xlsx"}:
            make_table(path, records, layout == "semicolon-bom")
        else:
            make_visual(path, records[0], layout, variant)
        docs.append(
            {
                "id": key,
                "cohort": "corrupt" if truncate_from is not None else "synthetic",
                "layout": layout,
                "path": filename,
                "sha256": sha256(path),
                "invoices": records,
            }
        )

    # The demo pair is deliberately stable across seeds and uses no real identities.
    demo = {
        "fields": dict(
            zip(
                FIELDS,
                (
                    "SYN-DEMO-2407",
                    "2025-07-18",
                    VENDORS[0],
                    BUYERS[0],
                    "100.00",
                    "8.00",
                    "108.00",
                    "USD",
                    "2025-08-17",
                ),
                strict=True,
            )
        ),
        "line_items": [
            {"description": "Network service", "quantity": "2", "unit_price": "50.00", "amount": "100.00"}
        ],
        "review_reasons": [],
    }
    revised = {**demo, "fields": {**demo["fields"], "tax": "13.00", "total": "113.00"}}
    add("demo-pdf", "demo/service-invoice.pdf", "native", [demo])
    add("demo-ledger", "demo/service-register.xlsx", "register", [{**revised, "line_items": []}])
    add("demo-revision", "documents/service-revision.pdf", "revised", [revised])
    add("demo-copy", "documents/service-copy.pdf", "alternate", [demo], variant=True)

    for i, (name, suffix, layout) in enumerate(
        [
            ("service-statement", "pdf", "continuation"),
            ("scan", "pdf", "scan"),
            ("mixed", "pdf", "hybrid"),
            ("photocopy", "jpg", "low-contrast"),
            ("receipt", "png", "receipt"),
            ("fax", "tiff", "two-frame"),
            ("arithmetic-review", "pdf", "arithmetic"),
            ("missing-tax", "pdf", "omitted"),
            ("legacy-register", "xls", "legacy"),
            ("regional-register", "xlsx", "multi-sheet"),
            ("flat-register", "csv", "flat"),
            ("export", "csv", "semicolon-bom"),
        ],
        1,
    ):
        records = [invoice(rng, i)]
        r = records[0]
        if suffix in {"xls", "xlsx", "csv"}:
            records.append(invoice(rng, 100 + i))
            for row in records:
                row["line_items"] = []  # summary registers have no printed itemization
        if layout == "receipt":
            for key in ("invoice_number", "customer_name", "due_date"):
                r["fields"][key] = None
            r["review_reasons"] = ["missing:invoice_number", "missing:customer_name"]
        if layout == "omitted":
            r["fields"]["tax"] = None  # even if inferable arithmetically, it is not printed
            r["review_reasons"] = ["missing:tax"]
        if layout == "arithmetic":
            r["fields"]["total"] = money(Decimal(r["fields"]["total"]) + Decimal("7.14"))
            r["review_reasons"] = ["total_mismatch"]  # score the printed total, NOT the repaired total
        if layout == "semicolon-bom":
            r["fields"]["customer_name"] = "Example, North; Division"
        if layout == "legacy":
            exempt = records[1]["fields"]
            exempt.update(tax="0.00", total=exempt["subtotal"])  # printed zero is not an omitted tax
        add(name, f"documents/{name}.{suffix}", layout, records, variant=layout == "scan")

    for source in ("demo/service-invoice.pdf", "demo/service-register.xlsx", "documents/receipt.png"):
        suffix = Path(source).suffix[1:]
        add(
            f"incomplete-{suffix}",
            f"corrupt/incomplete.{suffix}",
            "truncated-header",
            [],
            truncate_from=source,
        )
    pairs = [
        {"kind": kind, "left": "demo-pdf", "right": key, "differing_fields": differences}
        for kind, key, differences in [
            ("pdf-xlsx", "demo-ledger", ["tax", "total"]),
            ("pdf-pdf", "demo-revision", ["tax", "total"]),
            ("pdf-pdf", "demo-copy", []),
        ]
    ]
    result = {"schema_version": 1, "seed": seed, "documents": docs, "pairs": pairs}
    write_json(out / "manifest.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "fixtures")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    manifest = generate(args.out, args.seed)
    print(f"Generated {len(manifest['documents'])} files and their labels in {args.out}")
