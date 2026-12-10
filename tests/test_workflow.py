"""Worker-to-HTTP acceptance test. The two records and uploaded bills are fictional."""

import secrets
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook
from reportlab.pdfgen import canvas


def test_pdf_to_excel_discrepancy_correction_search_and_audit(tmp_path, monkeypatch):
    from ledgerlens.accounts import save_user
    from ledgerlens.api import create_app
    from ledgerlens.settings import Settings
    from ledgerlens.worker import run_one

    monkeypatch.delenv("LEDGERLENS_MODEL_DIR", raising=False)
    cfg = Settings(f"sqlite:///{tmp_path}/accept.db", tmp_path / "files", tmp_path / "users.json")
    user = ("operator", secrets.token_urlsafe(24))
    save_user(cfg.users, *user)
    app = create_app(cfg)
    fields = {
        "Invoice Number": "INV-9081",
        "Invoice Date": "2026-03-02",
        "Supplier": "Fictional Mobile Ltd",
        "Customer": "Example Office",
        "Subtotal": "58.00",
        "Tax": "2.00",
        "Total": "60.00",
        "Currency": "GBP",
    }
    pdf = BytesIO()
    page = canvas.Canvas(pdf)
    txt = page.beginText(65, 760)
    for line in ["SYNTHETIC TEST INVOICE"] + [f"{k}: {v}" for k, v in fields.items()]:
        txt.textLine(line)
    page.drawText(txt)
    page.showPage()
    page.save()
    xlsx = BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    ws.append(list(fields))
    ws.append([v if k != "Total" else "61.00" for k, v in fields.items()])
    wb.save(xlsx)
    wb.close()
    with TestClient(app) as cl:
        f = [
            ("files", ("fictional-invoice.pdf", pdf.getvalue())),
            ("files", ("fictional-ledger.xlsx", xlsx.getvalue())),
        ]
        added = cl.post("/api/v1/documents", auth=user, files=f)
        assert added.status_code == 202, added.text
        ids = [d["id"] for d in added.json()["documents"]]
        assert run_one(cfg, app.state.db) and run_one(cfg, app.state.db)
        detail = [cl.get(f"/api/v1/documents/{k}", auth=user).json() for k in ids]
        assert [x["status"] for x in detail] == ["completed", "completed"], [
            (x["status"], x["error"]) for x in detail
        ]
        assert len(detail[0]["invoices"]) == len(detail[1]["invoices"]) == 1
        inv = [x["invoices"][0] for x in detail]
        assert inv[0]["fields"]["total"] == "60.00" and inv[1]["fields"]["total"] == "61.00"
        for row in inv:
            assert "duplicate_invoice" in {i["code"] for i in row["issues"]}
        pic = cl.get("/api/v1/documents/" + ids[0] + "/pages/1/preview", auth=user)
        assert pic.status_code == 200 and pic.content.startswith(b"\x89PNG")
        result = cl.get("/api/v1/search", params={"q": "INV-9081", "mode": "keyword"}, auth=user).json()
        assert {r["document_id"] for r in result["results"]} == set(ids)
        compared = cl.post(
            "/api/v1/reconciliation", auth=user, json={"left_id": inv[0]["id"], "right_id": inv[1]["id"]}
        ).json()
        assert (
            compared["status"] == "mismatch"
            and next(r for r in compared["rows"] if r["field"] == "total")["delta"] == "1.00"
        )
        url = "/api/v1/invoices/" + inv[1]["id"]
        edit = {
            "changes": {"total": "60.00"},
            "version": 1,
            "reason": "Verified against the supplied control invoice.",
        }
        revised = cl.patch(url, auth=user, json=edit)
        assert revised.status_code == 200, revised.text
        assert (
            revised.json()["original_fields"]["total"] == "61.00"
            and revised.json()["history"][0]["actor"] == user[0]
        )
        assert cl.patch(url, auth=user, json=edit).status_code == 409
        saved = cl.get("/api/v1/reconciliation/" + compared["id"], auth=user).json()
        assert saved["right_version"] == 1 and saved["status"] == "mismatch"
