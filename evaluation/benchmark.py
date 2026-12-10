"""Measure the local parser → deterministic extractor → validator; no model, DB or network."""

import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from zipfile import BadZipFile

from . import carriers
from .common import HERE, read_json, sha256, write_json
from .metrics import ratio, score_document, summarize_processing, summarize_quality


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def environment():
    import ledgerlens

    backend = Path(ledgerlens.__file__).parent
    sources = [
        backend / "finance.py",
        backend / "review.py",
        backend / "provider.py",
        *sorted((backend / "parsing").glob("*.py")),
    ]
    tesseract = shutil.which("tesseract")
    return {
        "python": platform.python_version(),
        "os": platform.system(),
        "arch": platform.machine(),
        "available_cpu_count": len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else os.cpu_count(),
        "packages": {k: version(k) for k in ("pypdfium2", "Pillow", "openpyxl", "xlrd")},
        "tesseract": subprocess.run(
            [tesseract, "--version"], check=True, capture_output=True, text=True, timeout=10
        ).stdout.splitlines()[0]
        if tesseract
        else None,
        "omp_thread_limit": os.environ.get("OMP_THREAD_LIMIT"),
        "backend_source_sha256": _digest({str(p.relative_to(backend)): sha256(p) for p in sources}),
        "evaluation_source_sha256": _digest({p.name: sha256(p) for p in sorted(HERE.glob("*.py"))}),
    }


def _verified_inputs(manifest, base, carrier_dir):
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported fixture manifest version.")
    base = Path(base).resolve()
    inputs = []
    for d in manifest["documents"]:
        path = (base / d["path"]).resolve()
        if not path.is_relative_to(base) or not path.is_file() or sha256(path) != d["sha256"]:
            raise ValueError(f"Fixture integrity check failed: {d['id']}")
        if d["cohort"] not in ("synthetic", "corrupt"):
            raise ValueError(f"Unexpected local fixture cohort: {d['cohort']}")
        inputs.append((d, path))
    if carrier_dir is not None:
        for d in carriers.load_manifest()["documents"]:
            path = Path(carrier_dir) / d["path"]
            carriers.verify(d, path)  # opt-in is all-or-nothing; evaluation is always offline
            inputs.append((d, path))
    if len({d["id"] for d, _ in inputs}) != len(inputs):
        raise ValueError("Duplicate document ID in benchmark inputs.")
    return inputs


def _process(path, parse, extract, validate, input_errors):
    methods, issues = Counter(), Counter()
    records = []
    phase = "parsing"
    start = time.perf_counter()
    error = None

    def observed_pages():
        nonlocal phase
        with closing(parse(path, path.suffix[1:])) as pages:
            for page in pages:
                methods[page["method"]] += 1
                phase = "extraction"
                yield page
                phase = "parsing"
        phase = "extraction"

    try:
        with closing(observed_pages()) as pages:
            for record in extract(pages):
                phase = "validation"
                flags = validate(record["fields"], record["line_items"])
                issues.update(issue["code"] for issue in flags)
                records.append({**record, "issues": flags})
                phase = "extraction"
        status = "ok" if records else "no_records"
    except Exception as exc:  # noqa: BLE001 - one failed input must not truncate the denominator
        # A crash, missing dependency or validation bug is *not* correct input rejection.
        status = "rejected" if phase == "parsing" and isinstance(exc, input_errors) else "failed"
        error = {
            "stage": phase,
            "type": type(exc).__name__,
            "message": str(exc).replace(str(path), path.name)[:360],
        }
        records = []  # partial jobs do not receive credit
    elapsed = time.perf_counter() - start
    return records, {
        "status": status,
        "elapsed_s": elapsed,
        "pages": methods.total(),
        "page_methods": dict(methods),
        "invoices_returned": len(records),
        "issue_counts": dict(issues),
        "error": error,
    }


def _pair(pair, outputs, compare):
    lhs, rhs = (outputs[pair[key]] for key in ("left", "right"))
    result = {
        **pair,
        "predicted_status": "unresolved",
        "predicted_differing_fields": None,
        "missing_fields": None,
        "correct": False,
    }
    if len(lhs) != 1 or len(rhs) != 1:
        return result
    comparison = compare(lhs[0]["fields"], rhs[0]["fields"])
    differing = sorted(row["field"] for row in comparison["rows"] if row["status"] == "mismatch")
    missing = sorted(row["field"] for row in comparison["rows"] if row["status"] == "missing")
    known = sorted(pair["differing_fields"])
    return {
        **result,
        "predicted_status": comparison["status"],
        "predicted_differing_fields": differing,
        "missing_fields": missing,
        "correct": not missing
        and differing == known
        and comparison["status"] == ("mismatch" if known else "match"),
    }


def corrupt_summary(rows):
    # A disabled format handler would reject every bad *and* every good file.
    # Require a readable positive control of the same format in this run.
    readable = {
        r["format"]
        for r in rows
        if r["cohort"] == "synthetic" and r["pages"] and r["status"] in ("ok", "no_records")
    }
    group = [r for r in rows if r["cohort"] == "corrupt"]
    counts = Counter(r["status"] for r in group)
    rejected = sum(r["status"] == "rejected" and r["format"] in readable for r in group)
    timings = summarize_processing(group)
    return {
        "attempted": len(group),
        "rejected": rejected,
        "unverified_rejections": counts["rejected"] - rejected,
        "unexpected_failures": counts["failed"],
        "unexpectedly_readable": counts["ok"] + counts["no_records"],
        "rejection_rate": ratio(rejected, len(group)),
        "p50_s": timings["p50_s"],
        "p95_s": timings["p95_s"],
    }


def run(manifest, root, *, carrier_dir=None):
    # The production extractor consults environment settings when called without
    # a provider. Fail closed before any documents enter it; never use credentials.
    if os.getenv("LEDGERLENS_LLM_ENABLED", "").strip().casefold() not in ("", "0", "false"):
        raise ValueError("Offline benchmark: disable LEDGERLENS_LLM_ENABLED first.")
    inputs = _verified_inputs(manifest, root, carrier_dir)
    # Import once, outside per-document timings and exception handling. Misconfigured
    # software must never make the corrupt-rejection cohort look successful.
    from ledgerlens.finance import extract_invoices, validate
    from ledgerlens.parsing import ParseError, iter_pages
    from ledgerlens.review import compare_fields
    from PIL import UnidentifiedImageError
    from pypdfium2 import PdfiumError
    from xlrd.biffh import XLRDError

    input_errors = (ParseError, BadZipFile, PdfiumError, UnidentifiedImageError, XLRDError, csv.Error)
    context = environment()
    started = datetime.now(UTC).isoformat(timespec="seconds")
    rows, outputs = [], {}
    for d, path in inputs:
        records, stats = _process(path, iter_pages, extract_invoices, validate, input_errors)
        row = {k: d[k] for k in ("id", "cohort", "layout", "path", "sha256")}
        row.update(format=path.suffix[1:], **stats)
        if d["cohort"] != "corrupt":
            row["score"] = score_document(d["invoices"], records)
        rows.append(row)
        outputs[d["id"]] = records

    cohorts = {}
    for name in sorted({r["cohort"] for r in rows}):
        group = [r for r in rows if r["cohort"] == name]
        if name == "corrupt":
            cohorts[name] = corrupt_summary(rows)
        else:
            cohorts[name] = {
                "processing": summarize_processing(group),
                "quality": summarize_quality(r["score"] for r in group),
            }
    pairs = [_pair(p, outputs, compare_fields) for p in manifest.get("pairs", [])]
    return {
        "schema_version": 1,
        "started_utc": started,
        "pipeline": "local parser + deterministic extractor + validator",
        "seed": manifest.get("seed"),
        "fixture_manifest_sha256": _digest(manifest),
        "carrier_manifest_sha256": sha256(carriers.MANIFEST) if carrier_dir is not None else None,
        "environment": context,
        "cohorts": cohorts,
        "documents": rows,
        "pairs": pairs,
        "pair_exact_rate": ratio(sum(p["correct"] for p in pairs), len(pairs)),
    }


def save(report, out):
    out = Path(out)
    write_json(out / "evaluation.json", report)
    columns = (
        "id",
        "cohort",
        "format",
        "layout",
        "status",
        "pages",
        "invoices_returned",
        "elapsed_s",
        "fields_correct",
        "fields_labeled",
        "error_stage",
        "error_type",
    )
    with (out / "documents.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in report["documents"]:
            csv_row = {k: row[k] for k in columns if k in row}
            if row["error"]:
                csv_row.update(error_stage=row["error"]["stage"], error_type=row["error"]["type"])
            if "score" in row:
                metrics = summarize_quality([row["score"]])["fields"]
                csv_row.update(fields_correct=metrics["correct"], fields_labeled=metrics["labeled"])
            writer.writerow(csv_row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures", type=Path, default=HERE / "fixtures", help="Directory generated by evaluation.generate"
    )
    parser.add_argument(
        "--carrier-dir", type=Path, help="Also score BOTH independently labeled, verified local carrier PDFs"
    )
    parser.add_argument("--out", type=Path, default=HERE / "runs" / "latest")
    args = parser.parse_args()
    try:
        report = run(read_json(args.fixtures / "manifest.json"), args.fixtures, carrier_dir=args.carrier_dir)
        save(report, args.out)
    except (ImportError, ValueError, OSError) as exc:
        parser.exit(2, f"Benchmark setup failed: {exc}\n")
    for name, result in report["cohorts"].items():
        if name == "corrupt":
            print(f"{name}: {result['rejected']}/{result['attempted']} rejected")
        else:
            p, f = result["processing"], result["quality"]["fields"]
            print(
                f"{name}: {p['succeeded']}/{p['attempted']} processed; {f['correct']}/{f['labeled']} fields correct; "
                f"p50 {p['p50_s']:.3f}s, p95 {p['p95_s']:.3f}s"
            )
    print(f"Reports: {args.out / 'evaluation.json'}, {args.out / 'documents.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
