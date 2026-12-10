"""Small, fictional runs use the same entry point and acceptance checks as the 1,000-page run."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_evaluation_support import evaluation_path  # noqa: F401 - register module fixture

ROOT = Path(__file__).resolve().parents[1]


def cli(*args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "evaluation.workflow_stress", *map(str, args)],
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("fiction")
    out = tmp_path / "report.json"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    # Ambient settings must never select a different DB, provider, model, accounts or uploads.
    env = {
        **os.environ,
        "TMPDIR": str(scratch),
        "DATABASE_URL": "not-a-database-url",
        "LEDGERLENS_DATA": str(tmp_path / "must-not-create"),
        "LEDGERLENS_USERS": str(tmp_path / "must-not-read"),
        "LEDGERLENS_LLM_ENABLED": "1",
        "LEDGERLENS_DISABLE_SEMANTIC": "0",
        "LEDGERLENS_COMPOSE_ROLE": "invalid",
    }
    p = cli("--pages", 13, "--timeout", 50, "--out", out, env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    assert not list(scratch.iterdir()) and not (tmp_path / "must-not-create").exists()
    return json.loads(out.read_text())


def test_upload_to_retrievable_validated_invoices(sample):
    assert sample["ok"] and sample["pages_requested"] == 13
    w = sample["workflow"]
    assert w["upload_http"] == 202 and w["queued_status"] == "queued"
    assert w["terminal_status"] == "completed" and w["attempts"] == 1
    assert w["pages_done"] == w["pages_verified"] == w["line_items_verified"] == 13
    assert w["page_methods"] == {"native": 13} and w["ocr_pages"] == 0
    assert w["invoice_methods"] == {"deterministic": 2} and w["invoices_verified"] == 2
    assert w["findings"] == {"total_mismatch": 1} and w["needs_review"]
    assert w["embedded_pages"] == 0 and w["keyword_hit_page"] == 13
    assert w["events"] == ["queued", "parsing", "extracting", "validating", "completed"]
    assert w["timing_s"]["upload_to_results"] >= w["timing_s"]["worker_run_one"] > 0
    assert w["worker_peak_rss_mib"] > 0 and w["pages_per_s"] > 0
    assert len(w["input_sha256"]) == 64 and w["input_bytes"] > 0
    assert not sample["environment"]["semantic_enabled"] and not sample["environment"]["llm_enabled"]


def test_separate_worker_resumes_only_the_suffix_after_durable_checkpoint(sample):
    r = sample["recovery"]
    assert r["input_sha256"] == sample["workflow"]["input_sha256"]  # same deterministic 13 pages
    assert r["executed"] and r["pages_requested"] == 13
    assert r["interruption"]["terminal_invoice_rows"] == 0
    assert r["interruption"]["status"] == "processing" and r["interruption"]["attempts"] == 1
    assert r["interruption"]["committed_pages"] == r["preserved_prefix_rows"] == 11
    assert r["resume_parser_start"] == 12 and r["resume_pages_yielded"] == 2
    assert r["terminal_status"] == "completed" and r["attempts"] == 2
    assert r["pages_verified"] == 13 and r["invoices_verified"] == 2
    assert r["events"] == ["queued", "parsing", "parsing", "extracting", "validating", "completed"]
    assert "pages_per_s" not in r  # An intentional outage is not an uninterrupted throughput sample.


@pytest.mark.parametrize("option,value", [("--pages", 0), ("--pages", 1001), ("--timeout", 0), ("--timeout", 901)])
def test_invalid_budgets_create_nothing(option, value, tmp_path):
    out = tmp_path / "report.json"
    assert cli(option, value, "--out", out).returncode == 2
    assert not out.exists()


def test_wall_timeout_fails_the_cli_and_removes_workspace(tmp_path):
    out = tmp_path / "report.json"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    p = cli("--pages", 13, "--timeout", 1, "--out", out, env={**os.environ, "TMPDIR": str(scratch)})
    assert p.returncode == 1
    r = json.loads(out.read_text())
    assert not r["ok"] and "timeout" in r["error"] and r["suite_wall_s"] > 0
    assert not list(scratch.iterdir())


def test_rejects_missing_results_and_silent_marker_substitution(tmp_path):
    from evaluation import workflow_stress as bench
    from ledgerlens import db

    with pytest.raises(bench.CheckFailed, match="missing or extra invoices"):
        bench.verify_results([], "fiction", 2)
    engine = db.connect(bench.settings(tmp_path))
    try:
        db.initialize(engine)
        with engine.begin() as c:
            c.execute(db.documents.insert().values(id="fiction", filename="fiction.pdf", format="pdf",
                                                    sha256="a" * 64, bytes=1))
            c.execute(db.pages.insert(), [dict(document_id="fiction", number=n, label=f"Page {n}",
                                               method="native", text=bench.marker(1), details={}) for n in [1, 2]])
        with pytest.raises(bench.CheckFailed, match="persisted page or marker at 2"):
            bench.verify_pages(engine, "fiction", 2)
    finally:
        engine.dispose()
