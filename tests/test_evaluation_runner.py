"""Exercise file integrity, the public backend seams and serializable CLI reporting."""

import csv
import json
from pathlib import Path

import pytest
from test_evaluation_support import evaluation_path  # noqa: F401 - register module fixture

FIXTURES = Path(__file__).resolve().parents[1] / "evaluation" / "fixtures"


def test_runner_uses_real_parser_and_extractor_and_preserves_corrupt_cohort(tmp_path):
    from evaluation.benchmark import run, save

    corpus = json.loads((FIXTURES / "manifest.json").read_text())
    # Three lightweight files; the larger OCR benchmarks run via the CLI, not on each unit test.
    subset = {
        **corpus,
        "documents": [
            d for d in corpus["documents"] if d["id"] in {"demo-pdf", "demo-ledger", "incomplete-pdf"}
        ],
        "pairs": corpus["pairs"][:1],
    }
    report = run(subset, FIXTURES)
    assert set(report["cohorts"]) == {"synthetic", "corrupt"}
    good = report["cohorts"]["synthetic"]
    assert good["processing"]["attempted"] == 2
    assert good["processing"]["succeeded"] == 2
    assert good["quality"]["by_field"]["total"]["correct"] == 2
    assert report["cohorts"]["corrupt"]["rejected"] == 1
    assert "quality" not in report["cohorts"]["corrupt"]
    assert "carrier" not in report["cohorts"]
    assert report["pairs"][0]["predicted_differing_fields"] == ["tax", "total"]
    for row in report["documents"]:
        assert row["elapsed_s"] > 0 and row["id"]
    save(report, tmp_path)
    assert (
        json.loads((tmp_path / "evaluation.json").read_text()) == report
    )  # protected API reads this filename
    with (tmp_path / "documents.csv").open(newline="") as stream:
        assert len(list(csv.DictReader(stream))) == 3


def test_tampered_or_missing_fixture_is_a_setup_error_not_an_extraction_failure(tmp_path):
    from evaluation.benchmark import run

    d = {"id": "broken", "path": "wrong.csv", "sha256": "0" * 64, "cohort": "synthetic", "invoices": []}
    (tmp_path / "wrong.csv").write_text("not the expected data")
    with pytest.raises(ValueError, match="integrity"):
        run({"schema_version": 1, "documents": [d], "pairs": []}, tmp_path)


def test_unavailable_carrier_corpus_does_not_silently_disappear(tmp_path):
    from evaluation.benchmark import run

    with pytest.raises(ValueError, match="integrity"):
        run({"schema_version": 1, "documents": [], "pairs": []}, tmp_path, carrier_dir=tmp_path)


def test_offline_benchmark_refuses_enabled_model_before_processing(monkeypatch, tmp_path):
    from evaluation.benchmark import run

    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "true")
    with pytest.raises(ValueError, match="disable LEDGERLENS_LLM_ENABLED"):
        run({"schema_version": 1, "documents": [], "pairs": []}, tmp_path)


def test_unsupported_format_cannot_earn_credit_for_rejecting_corrupt_input():
    from evaluation.benchmark import corrupt_summary

    def row(cohort, fmt, status, pages):
        return {"cohort": cohort, "format": fmt, "status": status, "elapsed_s": 0.1, "pages": pages}

    rows = [
        row("synthetic", "pdf", "ok", 1),
        row("synthetic", "png", "rejected", 0),
        row("corrupt", "pdf", "rejected", 0),
        row("corrupt", "png", "rejected", 0),
        row("corrupt", "pdf", "failed", 0),
        row("corrupt", "pdf", "no_records", 1),
    ]
    s = corrupt_summary(rows)
    assert s["attempted"] == 4 and s["rejected"] == 1 and s["rejection_rate"] == 0.25
    assert s["unverified_rejections"] == s["unexpected_failures"] == s["unexpectedly_readable"] == 1
