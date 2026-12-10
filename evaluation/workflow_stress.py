"""Offline backend benchmark: authenticated multipart upload to persisted, retrievable invoice results."""

import argparse
import hashlib
import json
import os
import platform
import resource
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import HERE, read_json, sha256, write_json

ROOT = HERE.parent
MAX_PAGES = 1000
GROUP = 10
RECOVERY_PAGES = 23
RECOVERY_LEASE_S = 3
INTERRUPTED_EXIT = 75
DOCUMENT = "fictional-ledger.pdf"
API = "/api/v1"
clock = time.perf_counter


class CheckFailed(Exception):
    """Messages are benchmark-authored; never include a response body, token, path or row ID."""


def require(condition, message):
    if not condition:
        raise CheckFailed(message)


def marker(n):
    return f"FICTIONPAGE{n:04d}"


def fields(first, last, count):
    subtotal = 2 * (last - first + 1)
    return {
        "invoice_number": f"FABLE-{(first - 1) // GROUP + 1:04d}",
        "supplier_name": "Paper Moon Fictional Services",
        "customer_name": "Example Lantern Studio",
        "invoice_date": "2025-04-01",
        "due_date": "2025-05-01",
        "currency": "USD",
        "subtotal": f"{subtotal}.00",
        "tax": "1.00",
        # Deliberately print a one-cent discrepancy on the last bill. Never repair it in scoring.
        "total": f"{subtotal + 1}.{'01' if last == count else '00'}",
    }


def generate(path, count):
    from reportlab.pdfgen.canvas import Canvas

    require(1 <= count <= MAX_PAGES, "Fixture exceeds page budget")
    canvas = Canvas(str(path), pagesize=(612, 792), invariant=1, pageCompression=1)
    canvas.setTitle("Fictional workflow benchmark; not payable")
    for first in range(1, count + 1, GROUP):
        last = min(first + GROUP - 1, count)
        f = fields(first, last, count)
        for n in range(first, last + 1):
            lines = [f"Invoice number: {f['invoice_number']}", marker(n), "Fictional example. Not payable."]
            if n == first:
                lines += [
                    f"Supplier: {f['supplier_name']}", f"Customer: {f['customer_name']}",
                    f"Invoice date: {f['invoice_date']}", f"Due date: {f['due_date']}", "Currency: USD",
                ]
            lines += ["Description | Qty | Unit Price | Amount", f"Paper service {n:04d} | 1 | 2.00 | 2.00"]
            if n == last:
                lines += [f"Subtotal: {f['subtotal']}", "Tax: 1.00", f"Total: {f['total']}"]
            text = canvas.beginText(42, 740)
            for line in lines:
                text.textLine(line)
            canvas.drawText(text)
            canvas.showPage()
    canvas.save()


def block_network():
    # ASGI is in-process; asyncio needs a local socketpair, not DNS, bind or connect (even loopback).
    def guard(event, args):
        if (event == "socket.__new__" and args[1] != socket.AF_UNIX) or event in {
            "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname",
            "socket.gethostbyaddr", "socket.getnameinfo", "socket.sendto", "socket.sendmsg",
        }:
            raise CheckFailed("Network operation refused by offline benchmark")

    sys.addaudithook(guard)


def settings(work):
    from ledgerlens.settings import Settings

    return Settings(f"sqlite:///{work / 'ledger.db'}", work / "uploads", work / "users.json")


def peak_rss():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)


def observe_parser(mode, cut, trace):
    """Recovery probe only. Pass real pages through; exit just after the worker consumed a checkpoint."""
    from ledgerlens import parsing

    original = parsing.iter_pages

    def observed(path, ext, *, start_number=1):
        trace["starts"].append(start_number)
        with closing(original(path, ext, start_number=start_number)) as pages:
            for page in pages:
                trace["yielded"] += 1
                yield page
                if mode == "interrupt" and page["number"] == cut:
                    os._exit(INTERRUPTED_EXIT)  # Only in this disposable worker; no finally/lease release.

    parsing.iter_pages = observed


def _worker():
    """Fresh interpreter: API, result verification and PDF writer aren't in this worker's heap."""
    block_network()
    from ledgerlens import db, worker

    mode, cut = sys.argv[1:]
    cfg = settings(Path.cwd())
    trace = {"starts": [], "yielded": 0}
    if mode in ("interrupt", "resume"):
        cfg = replace(cfg, lease_seconds=RECOVERY_LEASE_S)
        observe_parser(mode, int(cut), trace)
    engine = db.connect(cfg)
    try:
        db.initialize(engine)
        start = clock()
        require(worker.run_one(cfg, engine), "Worker did not claim the uploaded document")
        elapsed = clock() - start
    finally:
        engine.dispose()
    print(json.dumps({"run_one_s": elapsed, "peak_rss_mib": peak_rss(), "parser": trace}))


def child_command(name, *args):
    return [sys.executable, "-c", f"from evaluation.workflow_stress import {name}; {name}()", *args]


def run_worker(work, mode="normal", cut=0):
    # This process belongs to the externally timed suite's process group.
    p = subprocess.run(child_command("_worker", mode, str(cut)), cwd=work, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       text=True, check=False)
    if mode == "interrupt":
        require(p.returncode == INTERRUPTED_EXIT, f"Expected controlled exit, got {p.returncode}")
        return {}
    require(p.returncode == 0, f"Worker exited {p.returncode}")
    return json.loads(p.stdout)


def verify_pages(engine, doc_id, count):
    from ledgerlens.db import pages
    from sqlalchemy import select

    methods = Counter()
    embedded = 0
    with engine.connect() as c:
        rows = c.execution_options(yield_per=32).execute(
            select(pages.c.number, pages.c.method, pages.c.text, pages.c.embedding)
            .where(pages.c.document_id == doc_id).order_by(pages.c.number)
        )
        for n, row in enumerate(rows, 1):
            marks = [s for s in row.text.splitlines() if s.startswith("FICTIONPAGE")]
            require(n == row.number and marks == [marker(n)], f"Wrong persisted page or marker at {n}")
            methods[row.method] += 1
            embedded += row.embedding is not None
    require(methods == {"native": count} and embedded == 0, "Wrong page count, method or embedding state")
    return {"pages_verified": methods.total(), "page_methods": dict(methods), "ocr_pages": methods["ocr"],
            "embedded_pages": embedded}


def verify_results(invoices, doc_id, count):
    methods, findings = Counter(), Counter()
    items = 0
    starts = range(1, count + 1, GROUP)
    require(len(invoices) == len(starts), "Results contain missing or extra invoices")
    for inv, first in zip(invoices, starts, strict=True):
        last = min(first + GROUP - 1, count)
        expected = fields(first, last, count)
        require((inv["document_id"], inv["first_page"], inv["last_page"]) == (doc_id, first, last),
                f"Wrong invoice page range at {first}")
        require(inv["fields"] == inv["original_fields"] == expected, f"Wrong invoice fields at {first}")
        require(inv["evidence"]["total"] == {"page": last, "quote": f"Total: {expected['total']}"},
                f"Wrong total evidence at {last}")
        issues = [(i["code"], i["field"]) for i in inv["issues"]]
        require(issues == ([("total_mismatch", "total")] if last == count else []),
                f"Wrong validation findings at {last}")
        findings.update(code for code, _ in issues)
        methods[inv["method"]] += 1
        require(len(inv["line_items"]) == last - first + 1, f"Wrong line-item count at {first}")
        for n, item in enumerate(inv["line_items"], first):
            desc = f"Paper service {n:04d}"
            require(tuple(item[k] for k in ("description", "quantity", "unit_price", "amount")) ==
                    (desc, "1", "2.00", "2.00") and
                    item["evidence"]["amount"] == {"page": n, "quote": f"{desc} | 1 | 2.00 | 2.00"},
                    f"Wrong line item or evidence at {n}")
            items += 1
    require(methods == {"deterministic": len(starts)}, "Unexpected extraction method")
    return {"invoices_verified": len(invoices), "line_items_verified": items,
            "findings": dict(findings), "invoice_methods": dict(methods)}


def payload(response, expected=200):
    require(response.status_code == expected, f"Expected HTTP {expected}, got {response.status_code}")
    return response.json()


def prefix_rows(engine, ident, cut):
    from ledgerlens.db import pages
    from sqlalchemy import select

    with engine.connect() as c:
        return c.execute(select(pages).where(pages.c.document_id == ident, pages.c.number <= cut)
                         .order_by(pages.c.number)).all()


def interrupt_and_wait(work, app, client, ident, cut, result):
    """Read the crash state independently; never update progress or advance a database clock by hand."""
    from ledgerlens.db import documents
    from sqlalchemy import select

    times = result["timing_s"]
    t = clock()
    run_worker(work, "interrupt", cut)
    times["interrupted_process_wall"] = clock() - t
    url = f"{API}/documents/{ident}"
    status = payload(client.get(url + "/status"))
    published = len(payload(client.get(url + "/results"))["invoices"])
    prefix = prefix_rows(app.state.db, ident, cut)
    verified = verify_pages(app.state.db, ident, cut)
    require(status["stage"] == "parsing" and status["status"] == "processing" and status["attempts"] == 1
            and status["pages_done"] == len(prefix) == cut and status["invoice_count"] == published == 0,
            "Interruption did not leave the expected durable prefix and no invoices")
    result["interruption"] = {"exit_code": INTERRUPTED_EXIT, "status": status["status"],
                              "attempts": status["attempts"], "committed_pages": verified["pages_verified"],
                              "terminal_invoice_rows": published, "lease_seconds": RECOVERY_LEASE_S}
    with app.state.db.connect() as c:
        expiry = c.scalar(select(documents.c.lease_until).where(documents.c.id == ident))
    require(expiry is not None, "Interrupted job did not retain a lease")
    remaining = expiry - time.time()
    require(remaining <= RECOVERY_LEASE_S + 0.1, "Unexpected recovery lease length")
    t = clock()
    time.sleep(max(0, remaining) + 0.01)
    times["lease_wait"] = clock() - t
    return prefix


def measure_case(work, count, result, phase, *, recovery=False):
    from fastapi.testclient import TestClient
    from ledgerlens.accounts import save_user
    from ledgerlens.api import create_app

    work.mkdir(mode=0o700)
    cfg = settings(work)
    path = work / DOCUMENT
    times = result["timing_s"] = {}
    t = clock()
    generate(path, count)
    times["generation"] = clock() - t
    result.update(input_sha256=sha256(path), input_bytes=path.stat().st_size)
    auth = ("fictional-reviewer", secrets.token_urlsafe(32))
    save_user(cfg.users, *auth)
    app = create_app(cfg)
    with TestClient(app) as client:
        require(client.get(API + "/documents").status_code == 401, "Expected private API")
        client.auth = auth
        phase("upload")
        with path.open("rb") as source:
            start = clock()
            response = client.post(API + "/documents", files={"files": (DOCUMENT, source, "application/pdf")})
            receipt, = payload(response, 202)["documents"]
        times["upload"] = clock() - start
        require(not receipt["duplicate"] and receipt["status"] == "queued"
                and receipt["bytes"] == result["input_bytes"], "New original was not queued")
        ident = receipt["id"]
        url = f"{API}/documents/{ident}"
        result.update(upload_http=response.status_code, queued_status=receipt["status"])
        cut = 11 if count > 11 else 1
        prefix = []
        if recovery:
            phase("interrupt")
            prefix = interrupt_and_wait(work, app, client, ident, cut, result)
        phase("worker")
        t = clock()
        worker = run_worker(work, "resume", cut) if recovery else run_worker(work)
        times.update(worker_process_wall=clock() - t, worker_run_one=worker["run_one_s"])
        result["worker_peak_rss_mib"] = worker["peak_rss_mib"]
        phase("read_results")
        t = clock()
        status = payload(client.get(url + "/status"))
        times["upload_to_status"] = clock() - start
        result.update(terminal_status=status["status"], attempts=status["attempts"], pages_done=status["pages_done"],
                      invoice_count=status["invoice_count"], needs_review=status["needs_review"])
        require(status["status"] == status["stage"] == "completed" and status["error"] is None and
                status["pages_done"] == count and status["attempts"] == (2 if recovery else 1) and status["needs_review"],
                "Unexpected terminal status, progress, review state or attempts")
        invoices = payload(client.get(url + "/results"))["invoices"]
        end = clock()
        times.update(status_and_results_get=end - t, upload_to_results=end - start)
        if not recovery:
            result["pages_per_s"] = count / times["upload_to_results"]

        phase("verify")
        require(sha256(cfg.storage / (ident + ".pdf")) == result["input_sha256"], "Stored original changed")
        result.update(verify_pages(app.state.db, ident, count), **verify_results(invoices, ident, count))
        require(status["invoice_count"] == len(invoices), "Status and result counts disagree")
        if recovery:
            require(prefix_rows(app.state.db, ident, cut) == prefix, "A committed prefix row changed on restart")
            require(worker["parser"] == {"starts": [cut + 1], "yielded": count - cut},
                    "Replacement parser did not resume at the next page")
            result.update(preserved_prefix_rows=len(prefix), resume_parser_start=worker["parser"]["starts"][0],
                          resume_pages_yielded=worker["parser"]["yielded"])
        events = payload(client.get(url + "/history"))["events"]
        stages = [e["stage"] for e in events]
        expected = ["queued", "parsing"] + (["parsing"] if recovery else []) + ["extracting", "validating", "completed"]
        require(stages == expected, "Unexpected history")
        result["events"] = stages
        result["event_interval_s"] = {
            f"{a['stage']}_to_{b['stage']}": (datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"])).total_seconds()
            for a, b in pairwise(events)
        }
        page = payload(client.get(f"{url}/pages/{count}"))
        require(page["number"] == count and marker(count) in page["text"].splitlines(), "Last page unreadable")
        t = clock()
        search = payload(client.get(API + "/search", params={"q": marker(count), "mode": "keyword"}))
        times["keyword_search"] = clock() - t
        hits = search["results"]
        require(search["engine"] == "keyword" and len(hits) == 1 and hits[0]["document_id"] == ident and
                hits[0]["page"] == count and marker(count) in hits[0]["snippet"], "Wrong last-page search hit")
        result["keyword_hit_page"] = hits[0]["page"]
        times["verification_including_search"] = clock() - end
        result["api_driver_peak_rss_mib"] = peak_rss()


def source_digest():
    digest = hashlib.sha256()
    for path in sorted((ROOT / "backend" / "ledgerlens").rglob("*.py")):
        digest.update(f"{path.relative_to(ROOT)}\0{sha256(path)}\n".encode())
    return digest.hexdigest()


def _suite():
    """Only called inside a fresh supervisor-owned directory with a fixed child environment."""
    os.umask(0o077)
    block_network()
    data: dict = {"ok": False, "phase": "setup"}

    def phase(name):
        data["phase"] = name
        write_json(Path("progress.new"), data)
        os.replace("progress.new", "progress.json")

    try:
        phase("setup")
        data["environment"] = {
            "python": platform.python_version(), "os": platform.system(), "kernel": platform.release(),
            "arch": platform.machine(), "cpu_affinity_count": len(os.sched_getaffinity(0))
            if hasattr(os, "sched_getaffinity") else os.cpu_count(), "sqlite": sqlite3.sqlite_version,
            "packages": {p: version(p) for p in ("reportlab", "pypdfium2", "sqlalchemy", "fastapi", "starlette")},
            "backend_source_sha256": source_digest(), "benchmark_sha256": sha256(Path(__file__)),
            "transport": "in-process ASGI", "database": "private file-backed SQLite (WAL)",
            "llm_enabled": os.environ["LEDGERLENS_LLM_ENABLED"] != "0",
            "semantic_enabled": os.environ["LEDGERLENS_DISABLE_SEMANTIC"] != "1",
            "omp_thread_limit": int(os.environ["OMP_THREAD_LIMIT"]),
            "network_guard": "Python audit hook denies network sockets, DNS and connects in driver and workers",
            "rss_metric": "ru_maxrss, RUSAGE_SELF in MiB; per-process lifetime high-water marks, not additive",
        }
        count = int(sys.argv[1])
        data["workflow"] = {}
        measure_case(Path.cwd() / "normal", count, data["workflow"], lambda name: phase("workflow/" + name))
        if count > 1:
            recovery_count = min(count, RECOVERY_PAGES)
            data["recovery"] = {"executed": True, "pages_requested": recovery_count}
            measure_case(Path.cwd() / "recovery", recovery_count, data["recovery"],
                         lambda name: phase("recovery/" + name), recovery=True)
        else:
            data["recovery"] = {"executed": False, "reason": "Requires at least two pages"}
        require(data["environment"]["backend_source_sha256"] == source_digest(), "Backend changed during run")
        data["ok"] = True
        phase("complete")
    except Exception as exc:  # noqa: BLE001 - retain the last phase without publishing response/SQL bodies.
        data["error"] = str(exc) if isinstance(exc, CheckFailed) else type(exc).__name__
        phase(data["phase"])


def run_workflow(count=MAX_PAGES, timeout=180):
    if type(count) is not int or not 1 <= count <= MAX_PAGES:
        raise ValueError("pages must be an integer in 1..1000")
    if type(timeout) is not int or not 1 <= timeout <= 900:
        raise ValueError("timeout must be an integer in 1..900 seconds")
    report = {"schema_version": 1, "workload": "fictional native PDF, authenticated upload through results",
              "pages_requested": count, "timeout_s_total": timeout, "ok": False,
              "started_utc": datetime.now(UTC).isoformat(timespec="seconds")}
    with TemporaryDirectory(prefix="ledgerlens-workflow-") as tmp:
        env = {"PATH": os.defpath, "PYTHONPATH": os.pathsep.join(map(str, [ROOT, ROOT / "backend"])),
               "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "HOME": tmp, "TMPDIR": tmp,
               "XDG_CACHE_HOME": tmp, "LEDGERLENS_LLM_ENABLED": "0", "LEDGERLENS_DISABLE_SEMANTIC": "1",
               "HF_HUB_OFFLINE": "1", "OMP_THREAD_LIMIT": "1", "OPENBLAS_NUM_THREADS": "1"}
        start = clock()
        proc = subprocess.Popen(child_command("_suite", str(count)), cwd=tmp, env=env, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        error = None
        try:
            if proc.wait(timeout=timeout) != 0:
                error = f"Suite exited {proc.returncode}"
        except subprocess.TimeoutExpired:
            error = "Suite exceeded total wall timeout"
        finally:
            # On failure also stop a worker blocked in native code; never signal the caller's group.
            if proc.returncode != 0:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=5)
        report["suite_wall_s"] = clock() - start
        progress = Path(tmp) / "progress.json"
        if progress.is_file():
            report.update(read_json(progress))
        else:
            error = error or "No suite report"
        if error:
            report.update(ok=False, error=error)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=MAX_PAGES, help="Native pages, 1..1000")
    parser.add_argument("--timeout", type=int, default=180, help="Total suite wall seconds, 1..900")
    parser.add_argument("--out", type=Path, default=HERE / "runs" / "workflow.json")
    args = parser.parse_args()
    try:
        report = run_workflow(args.pages, args.timeout)
    except ValueError as exc:
        parser.error(str(exc))
    write_json(args.out, report)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
