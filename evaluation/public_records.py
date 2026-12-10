"""Verify only the five pinned UK originals through disposable, authenticated LedgerLens HTTP/worker processes."""

import argparse
import csv
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from datetime import time as daytime
from decimal import Decimal, InvalidOperation
from hashlib import sha256 as digest
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import HERE, read_json, sha256, write_json

PIN_FILE = HERE / "public_records_manifest.json"
FIELDS = ("subtotal", "tax", "total")
MIME = {
    "pdf": "application/pdf",
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
NUMBERS = re.compile(r"(?<![\d.,])-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d.,])")


def require(ok, message):
    if not ok:
        raise ValueError(message)  # Only check names/HTTP statuses, never response bodies or source text.


def local_sockets_only(event, args):
    if (event == "socket.__new__" and args[1] != socket.AF_UNIX) or event in {
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
    }:
        raise RuntimeError("Internet sockets and DNS are disabled for this verification")


def pinned(directory, d):
    p = directory / d["path"]
    require(
        p.is_file() and p.stat().st_size == d["bytes"] and sha256(p) == d["sha256"],
        f"Missing or changed pinned original: {d['id']}",
    )
    return p


def _child(role):
    sys.addaudithook(local_sockets_only)
    if role == "api":
        import uvicorn

        uvicorn.run(
            "ledgerlens.api:create_app", factory=True, uds="api.sock", access_log=False, log_level="error"
        )
    elif role == "worker":
        # Use the actual worker entry point, including its persisted queue and job timeout.
        import runpy

        sys.argv = ["ledgerlens.worker", "--once"]
        runpy.run_module("ledgerlens.worker", run_name="__main__")
    else:
        raise ValueError("Unknown process role")


def child(role, work, backend):
    # Do not inherit the host's .env, proxy, database, model or account settings.
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from evaluation.public_records import _child; _child(sys.argv[1])",
            role,
        ],
        cwd=work,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={
            "HOME": str(work),
            "PATH": os.defpath,
            "TMPDIR": str(work),
            "LANG": "C.UTF-8",
            "PYTHONPATH": os.pathsep.join(map(str, (backend, HERE.parent))),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LEDGERLENS_DATA": str(work),
            "LEDGERLENS_DISABLE_SEMANTIC": "1",
            "LEDGERLENS_LLM_ENABLED": "0",
            "LEDGERLENS_OCR_LANGUAGES": "eng",
            "OMP_THREAD_LIMIT": "1",
        },
    )


@contextmanager
def application(work, backend):
    import httpx
    from ledgerlens.accounts import save_user

    auth = ("local-verifier", secrets.token_urlsafe(32))
    save_user(work / "users.json", *auth)
    with child("api", work, backend) as api:
        try:
            with httpx.Client(
                base_url="http://localhost",
                timeout=45,
                trust_env=False,
                transport=httpx.HTTPTransport(uds=str(work / "api.sock")),
            ) as client:
                deadline = time.monotonic() + 25
                while api.poll() is None and time.monotonic() < deadline:
                    try:
                        if client.get("/health/ready").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    raise RuntimeError("Private Uvicorn server did not become ready")
                require(
                    client.get("/api/v1/documents").status_code == 401, "Private API did not require auth"
                )
                client.auth = auth
                yield client
        finally:
            api.terminate()
            try:
                api.wait(timeout=10)
            except subprocess.TimeoutExpired:
                api.kill()
                api.wait()


def payload(response, status=200):
    require(response.status_code == status, f"Expected HTTP {status}, got {response.status_code}")
    return response.json()


def source_rows(path):
    """Read original table rows independently of LedgerLens's page/block code (no writes, no formulas run)."""
    if path.suffix == ".csv":
        # This pinned export has no BOM and contains Windows text beyond its ASCII header.
        with path.open(encoding="cp1252", newline="") as f:
            yield from csv.reader(f)
    elif path.suffix == ".xlsx":
        from openpyxl import load_workbook

        def cell(v):
            if v is None:
                return ""
            if isinstance(v, datetime) and v.time() == daytime():
                return v.date().isoformat()
            if isinstance(v, (datetime, date, daytime)):
                return v.isoformat()
            return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)

        with closing(load_workbook(path, read_only=True, data_only=True, keep_links=False)) as book:
            for sheet in book.worksheets:
                sheet.reset_dimensions()
                for row in sheet.values:
                    yield [cell(v) for v in row]


def score(invoices, labels, pages):
    checks = []
    counts = Counter({k: 0 for k in ("correct", "wrong", "missing")})
    for label in labels:
        n = label["page"]
        records = [r for r in invoices if r["first_page"] == r["last_page"] == n]
        fields = {}
        for key in FIELDS:
            verdict = "missing"
            if len(records) > 1:
                verdict = "wrong"  # Non-unique association is not credit.
            elif records and (value := records[0]["fields"].get(key)) is not None:
                proof = records[0]["evidence"].get(key, {})
                quote = proof.get("quote", "")
                expected = Decimal(label[key])
                grounded = (
                    proof.get("page") == n
                    and bool(quote)
                    and quote in pages[n]["text"]
                    and any(Decimal(match.replace(",", "")) == expected for match in NUMBERS.findall(quote))
                )
                try:
                    verdict = "correct" if Decimal(value) == expected and grounded else "wrong"
                except (TypeError, InvalidOperation):
                    verdict = "wrong"
            fields[key] = {"independent_label": label[key], "result": verdict}
            counts[verdict] += 1
        checks.append({"page": n, "source_method": pages[n]["method"], "fields": fields})
    return checks, dict(counts)


def measure(client, work, backend, directory, d):
    path = pinned(directory, d)
    ext = path.suffix[1:]
    started = time.perf_counter()
    with path.open("rb") as f:
        response = client.post("/api/v1/documents", files={"files": (path.name, f, MIME[ext])})
    (receipt,) = payload(response, 202)["documents"]
    require(
        not receipt["duplicate"] and receipt["status"] == "queued" and receipt["bytes"] == d["bytes"],
        "Authenticated upload did not queue a new, complete original",
    )
    ident = receipt["id"]
    route = f"/api/v1/documents/{ident}"
    worker_start = time.perf_counter()
    with child("worker", work, backend) as worker:
        try:
            require(worker.wait(timeout=180) == 0, "Worker process did not exit cleanly")
        except subprocess.TimeoutExpired:
            worker.kill()
            raise
    worker_seconds = time.perf_counter() - worker_start
    status = payload(client.get(route + "/status"))
    invoices = payload(client.get(route + "/results"))["invoices"]
    result_seconds = time.perf_counter() - started
    require(
        status["status"] in {"failed", "completed"} and status["invoice_count"] == len(invoices),
        "Worker status/results disagree or did not reach a terminal state",
    )
    details = payload(client.get(route))
    pages = {p["number"]: payload(client.get(f"{route}/pages/{p['number']}")) for p in details["pages"]}
    require(
        list(pages) == list(range(1, d["pages"] + 1)) and len(pages) == status["pages_done"],
        "Expected source pages are missing, duplicate or out of order",
    )
    require(all(p["number"] == n and p["text"].strip() for n, p in pages.items()), "Unreadable source page")
    rows = None
    if "rows" in d:
        # Compare API text for every row block, not merely the first and last records. Use each
        # actual block's 1-based range; row breaks inside quoted cells are preserved as content.
        rows = 0
        with closing(source_rows(path)) as original:
            for page in pages.values():
                span = re.search(r"Rows (\d+)–(\d+)$", page["label"])
                if span is None or int(span[1]) != rows + 1:
                    raise ValueError("Non-contiguous table block")
                end = int(span[2])
                chunk = [next(original) for _ in range(end - rows)]
                require(
                    "\n".join("\t".join(r) for r in chunk) == page["text"],
                    "Stored block differs from source rows",
                )
                rows = end
            require(next(original, None) is None and rows == d["rows"], "Table row count differs from source")
    search = payload(client.get("/api/v1/search", params={"q": d["search"], "mode": "keyword", "limit": 100}))
    hit = any(
        h["document_id"] == ident
        and h["page"] == d["hit_page"]
        and d["search"].casefold() in h["snippet"].casefold()
        for h in search["results"]
    )
    require(search["engine"] == "keyword", "Unexpected search engine")
    unchanged = sha256(work / "uploads" / f"{ident}.{ext}") == d["sha256"] and pinned(directory, d) == path
    require(unchanged, "Stored or cached original differs from its source pin")
    checks, counts = score(invoices, d["labels"], pages)
    ranges = [(r["first_page"], r["last_page"]) for r in invoices]
    proofs = [
        (r["first_page"], r["last_page"], r["evidence"].get(k, {}))
        for r in invoices
        for k, v in r["fields"].items()
        if v is not None
    ]
    grounded = all(
        p.get("page") in pages
        and first <= p["page"] <= last
        and p.get("quote")
        and p["quote"] in pages[p["page"]]["text"]
        for first, last, p in proofs
    )
    ok = (
        status["status"] == "completed"
        and hit
        and grounded
        and ranges == [(r["page"], r["page"]) for r in d["labels"]]
        and not counts["wrong"]
        and not counts["missing"]
        and status["needs_review"]
        and status["attempts"] == 1
        and status["error"] is None
        and all(r["method"] == "deterministic" and r["fields"] == r["original_fields"] for r in invoices)
    )
    return {
        "id": d["id"],
        "publisher": d["publisher"],
        "kind": d["kind"],
        "url": d["url"],
        "format": ext,
        "input_bytes": d["bytes"],
        "sha256": d["sha256"],
        "cached_and_stored_bytes_verified": unchanged,
        "upload_http": response.status_code,
        "status": status["status"],
        "attempts": status["attempts"],
        "stages": [e["stage"] for e in details["events"]],
        "needs_review": status["needs_review"],
        "pages_or_blocks": len(pages),
        "page_methods": dict(Counter(p["method"] for p in pages.values())),
        "tabular_source_rows_verified": rows,
        "keyword_hit_page": d["hit_page"] if hit else None,
        "invoice_count": len(invoices),
        "invoice_page_ranges": ranges,
        "invoice_methods": dict(Counter(r["method"] for r in invoices)),
        "field_spans_checked": len(proofs),
        "all_field_spans_literal": grounded,
        "findings_by_code": dict(Counter(i["code"] for r in invoices for i in r["issues"])),
        "money_checks": checks,
        "money_counts": counts,
        "passed": ok,
        "worker_process_s": round(worker_seconds, 3),
        "upload_to_results_s": round(result_seconds, 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    directory = args.source_dir.resolve(strict=True)
    require(
        not args.out.resolve().is_relative_to(directory), "Report may not overwrite an input or provenance"
    )
    sys.addaudithook(local_sockets_only)
    os.umask(0o077)
    from ledgerlens import __file__ as ledgerlens_file

    backend = Path(ledgerlens_file).resolve().parents[1]
    pins = read_json(PIN_FILE)["documents"]
    require(len(pins) == len({d["sha256"] for d in pins}) == 5, "Expected five distinct source pins")
    for d in pins:
        pinned(directory, d)
    with TemporaryDirectory(prefix="ll-uk-") as tmp:
        work = Path(tmp).resolve()
        with application(work, backend) as client:
            documents = [measure(client, work, backend, directory, d) for d in pins]
            listing = payload(client.get("/api/v1/documents"))
            require(
                listing["total"] == len(listing["documents"]) == len(pins), "Wrong final document inventory"
            )
    counts = {k: sum(d["money_counts"][k] for d in documents) for k in ("correct", "wrong", "missing")}
    passed = sum(d["passed"] for d in documents)
    write_json(
        args.out,
        {
            "run_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "scope": "Pinned official originals only; Brighton HTML excluded.",
            "method": "Authenticated multipart HTTP via private Uvicorn Unix socket; separate worker --once, disposable SQLite, local English Tesseract; internet sockets/DNS denied in Python; LLM and embeddings disabled.",
            "scoring": "Compare the independent net/VAT/total labels with the single invoice on that physical page and a literal source quote containing the number. No record/value = missing; incorrect, ungrounded or nonunique = wrong. Zero for a register is expected, not an extraction failure.",
            "limits": "Not an all-field or unseen-file benchmark. Pages 1–6 of Dover include narrative and poor receipt text, not adjudicated receipt totals. Identifiers, parties, line items, dates and currency were not scored. Rows include headers/preamble; null means the PDF has no structured row blocks. Review flags are not payment approvals.",
            "redaction": "Only publisher provenance, counts, page references, independent monetary labels and check outcomes; no source quotes, transaction rows, party/record identifiers, payment instructions or access material.",
            "environment": {
                "finance_sha256": sha256(backend / "ledgerlens" / "finance.py"),
                "backend_source_sha256": digest(
                    "".join(
                        f"{p.relative_to(backend)}:{sha256(p)}\n"
                        for p in sorted((backend / "ledgerlens").rglob("*.py"))
                    ).encode()
                ).hexdigest(),
                "manifest_sha256": sha256(PIN_FILE),
                "runner_sha256": sha256(Path(__file__)),
                "packages": {n: version(n) for n in ("pypdfium2", "openpyxl", "uvicorn", "fastapi")},
                "python": sys.version.split()[0],
                "tesseract": subprocess.check_output(["tesseract", "--version"], text=True).splitlines()[0],
            },
            "documents": documents,
            "summary": {
                "documents": len(documents),
                "passed": passed,
                "completed": sum(d["status"] == "completed" for d in documents),
                "searchable": sum(d["keyword_hit_page"] is not None for d in documents),
                "invoices": sum(d["invoice_count"] for d in documents),
                "money": counts,
            },
        },
    )
    print(f"{passed}/{len(pins)} documents passed; monetary checks {counts}")
    return 0 if passed == len(pins) else 1


if __name__ == "__main__":
    raise SystemExit(main())
