"""Small native-PDF runs exercise exactly the CLI path used for 1,000 pages."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_evaluation_support import evaluation_path  # noqa: F401 - register module fixture

ROOT = Path(__file__).resolve().parents[1]


def test_stress_child_reads_each_native_page_and_measures_itself(tmp_path):
    report = tmp_path / "stress.json"
    subprocess.run(
        [sys.executable, "-m", "evaluation.stress", "--pages", "7", "--out", str(report)],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},
        check=True,
        timeout=60,
    )
    data = json.loads(report.read_text())
    assert data["ok"] is True and data["pages_requested"] == data["pages_verified"] == 7
    assert data["page_methods"] == {"native": 7}
    assert len(data["input_sha256"]) == 64 and data["input_bytes"] > 0
    assert data["parse_s"] > 0 and data["pages_per_s"] > 0 and data["peak_rss_mib"] > 0
    assert not list(tmp_path.glob("*.pdf"))


def test_stress_refuses_unbounded_page_counts(tmp_path):
    from evaluation.stress import generate_pdf

    for pages in (0, -1, 1001):
        with pytest.raises(ValueError):
            generate_pdf(tmp_path / "stress.pdf", pages)
    assert not (tmp_path / "stress.pdf").exists()
