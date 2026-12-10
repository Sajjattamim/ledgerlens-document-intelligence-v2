"""Bounded, native-text-only PDF parser stress test; never an estimate for 1,000 OCR pages."""

import argparse
import json
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import HERE, sha256, write_json

MAX_PAGES = 1000


def marker(number):
    return f"SYNTHETIC-PAGE-{number:04d}"


def generate_pdf(path, count):
    if not 1 <= count <= MAX_PAGES:
        raise ValueError(f"pages must be in 1..{MAX_PAGES}")
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(path), pagesize=(612, 792), invariant=1, pageCompression=1)
    canvas.setTitle("SYNTHETIC native-text stress fixture")
    for number in range(1, count + 1):
        canvas.drawString(40, 720, marker(number))
        canvas.drawString(
            40, 685, "Fictional service register. This is a native-text parser workload, not an actual bill."
        )
        canvas.drawString(40, 660, f"Service period entry: {number}. No payment requested.")
        canvas.showPage()
    canvas.save()


def measure(path, count):
    import resource  # Linux/macOS. Do not substitute Python heap usage for process RSS.

    from ledgerlens.parsing import iter_pages

    methods = Counter()
    verified = 0
    error = None
    started = time.perf_counter()
    try:
        with closing(iter_pages(path, "pdf")) as pages:
            for page in pages:
                number = verified + 1
                if (
                    page["number"] != number
                    or marker(number) not in page["text"].splitlines()
                    or page["method"] != "native"
                    or number > count
                ):
                    raise ValueError(f"Wrong sequence, marker, or extraction method at page {number}.")
                methods[page["method"]] += 1
                verified = number
        if verified != count:
            raise ValueError(f"Ended after {verified} pages; expected {count}.")
    except Exception as exc:  # noqa: BLE001 - preserve verified-page count on a parser failure
        error = f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - started
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "ok": error is None,
        "error": error,
        "pages_verified": verified,
        "page_methods": dict(methods),
        "parse_s": elapsed,
        "pages_per_s": verified / elapsed if elapsed else None,
        "peak_rss_mib": peak / (1024**2 if sys.platform == "darwin" else 1024),
    }


def run_stress(count=MAX_PAGES, timeout=180):
    if not (1 <= count <= MAX_PAGES and 1 <= timeout <= 900):
        raise ValueError(f"pages must be 1..{MAX_PAGES}; timeout 1..900 seconds per phase")
    report = {
        "schema_version": 1,
        "workload": "native PDF parsing, in-order text marker on every page",
        "pages_requested": count,
        "timeout_s_per_phase": timeout,
        "ok": False,
    }
    # Both are fresh interpreters: generator allocations must not inflate parser RSS.
    with TemporaryDirectory(prefix="ledgerlens-native-stress-") as tmp:
        path = Path(tmp) / "register.pdf"
        cmd = [sys.executable, "-m", "evaluation.stress", "--pages", str(count), "--_path", str(path)]
        try:
            start = time.perf_counter()
            subprocess.run([*cmd, "--_phase", "generate"], check=True, timeout=timeout)
            report.update(
                generation_wall_s=time.perf_counter() - start,
                input_bytes=path.stat().st_size,
                input_sha256=sha256(path),
            )
            result = subprocess.run(
                [*cmd, "--_phase", "parse"], check=False, capture_output=True, text=True, timeout=timeout
            )
            if result.returncode != 0:
                report["error"] = f"Parser child exited {result.returncode}: {result.stderr[-500:].strip()}"
            else:
                report.update(json.loads(result.stdout))
        except subprocess.TimeoutExpired:
            report["error"] = f"Child exceeded {timeout}s timeout."
        except subprocess.CalledProcessError as exc:
            report["error"] = f"Generator exited {exc.returncode}."
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pages", type=int, default=MAX_PAGES, help="1..1000 native PDF pages (default: 1000)"
    )
    parser.add_argument(
        "--timeout", type=int, default=180, help="Wall time limit per child, in seconds (1..900)"
    )
    parser.add_argument("--out", type=Path, default=HERE / "runs" / "stress.json")
    parser.add_argument("--_phase", choices=["generate", "parse"], help=argparse.SUPPRESS)
    parser.add_argument("--_path", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args._phase == "generate":
        generate_pdf(args._path, args.pages)
        return 0
    if args._phase == "parse":
        print(json.dumps(measure(args._path, args.pages), allow_nan=False))
        return 0
    try:
        report = run_stress(args.pages, args.timeout)
    except ValueError as exc:
        parser.error(str(exc))
    write_json(args.out, report)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
