"""Network-free tests of official, separately sourced carrier samples."""

import hashlib
import io
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_evaluation_support import evaluation_path  # noqa: F401 - register module fixture

ROOT = Path(__file__).resolve().parents[1]


def test_official_manifest_pins_sources_and_only_scores_transcribed_fields():
    from evaluation.carriers import load_manifest

    manifest = load_manifest()
    docs = {d["id"]: d for d in manifest["documents"]}
    assert len(docs) == 2
    assert len({d["sha256"] for d in docs.values()}) == 2
    for d in docs.values():
        assert d["cohort"] == "carrier" and d["url"].startswith("https://www.att.com/")
        assert d["size_bytes"] > 0 and len(d["sha256"]) == 64
        assert d["invoices"][0]["fields"].keys() == d["evidence"].keys()
        assert all(v["page"] >= 1 and "text" not in v for v in d["evidence"].values())
        assert not list((ROOT / "evaluation" / "fixtures").rglob(d["path"]))
    assert docs["att-wireless-guide"]["invoices"][0]["fields"]["total"] == "195.69"
    guide = docs["att-wireless-guide"]
    assert guide["invoices"][0]["accepted_alternatives"]["supplier_name"] == ["AT&T Mobility, LLC"]
    assert guide["evidence"]["supplier_name"]["alternatives"][0]["page"] == 6
    assert docs["att-wireless-sample"]["invoices"][0]["fields"]["total"] is None
    assert docs["att-wireless-sample"]["invoices"][0]["fields"]["due_date"] == "2010-07-06"
    assert "currency" not in docs["att-wireless-guide"]["invoices"][0]["fields"]


def test_download_validates_then_reuses_verified_bytes_without_network(tmp_path):
    from evaluation.carriers import fetch_one

    raw = b"%PDF-1.4\n" + b"Test of download integrity\n"
    doc = {
        "path": "test.pdf",
        "url": "https://www.att.com/test.pdf",
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    opener = Mock(return_value=io.BytesIO(raw))
    path = fetch_one(doc, tmp_path, opener=opener)
    assert path.read_bytes() == raw
    assert fetch_one(doc, tmp_path, opener=opener) == path
    assert opener.call_count == 1
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="integrity"):
        fetch_one(doc, tmp_path, opener=opener)
    assert opener.call_count == 1 and path.read_bytes() == b"changed"


@pytest.mark.parametrize("bad", [b"%PDF-short", b"%PDF-" + b"x" * 112, b"%PDF-unknown", b"<html>oops!!"])
def test_invalid_response_never_becomes_a_cached_sample(tmp_path, bad):
    from evaluation.carriers import fetch_one

    doc = {
        "path": "test.pdf",
        "url": "https://www.att.com/test.pdf",
        "size_bytes": 12,
        "sha256": hashlib.sha256(b"%PDF-genuine").hexdigest(),
    }
    with pytest.raises(ValueError):
        fetch_one(doc, tmp_path, opener=lambda *a, **kw: io.BytesIO(bad))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("url", "path"),
    [
        ("http://www.att.com/x", "s.pdf"),
        ("https://example.org/x", "s.pdf"),
        ("https://www.att.com/x", "../x.pdf"),
    ],
)
def test_metadata_is_restricted_before_any_request(tmp_path, url, path):
    from evaluation.carriers import fetch_one

    opener = Mock(side_effect=AssertionError("must not fetch"))
    with pytest.raises(ValueError):
        fetch_one({"path": path, "url": url, "size_bytes": 12, "sha256": "a" * 64}, tmp_path, opener=opener)
