"""Keyword retrieval, page attribution, and operation without a model."""

import pytest
from ledgerlens import retrieval


def page(number, text, embedding=None, *, doc="a", filename="example.pdf"):
    return {
        "document_id": doc,
        "filename": filename,
        "page": number,
        "label": f"Page {number}",
        "text": text,
        "embedding": embedding,
    }


def test_keyword_finds_literal_identifier_and_snips_around_the_best_match(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLENS_MODEL_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr(retrieval, "embed", lambda _: pytest.fail("keyword search attempted inference"))
    rows = [
        page(1, "A prefix match: INV-70430"),
        page(2, "Unrelated information"),
        page(3, "Preamble. " * 120 + "\nPayment ref: iNv-7043\nwas cleared. " + "Details. " * 100),
    ]
    found = retrieval.search("INV-7043", "keyword", iter(rows), limit=2)
    assert found["engine"] == "keyword"
    exact, partial = found["results"]
    assert (exact["document_id"], exact["filename"], exact["page"], exact["label"]) == (
        "a",
        "example.pdf",
        3,
        "Page 3",
    )
    assert "Payment ref: iNv-7043 was cleared." in exact["snippet"]
    assert len(exact["snippet"]) <= 300
    assert partial["page"] == 1 and exact["score"] > partial["score"] > 0
    assert set(exact) == {"document_id", "filename", "page", "label", "snippet", "score"}


def test_missing_model_never_masquerades_as_semantic(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLENS_MODEL_DIR", str(tmp_path / "absent"))
    assert retrieval.embed("Test invoice") is None
    rows = [page(1, "Spare parts")]
    with pytest.raises(retrieval.SearchUnavailable, match="fetch_search_model"):
        retrieval.search("parts", "semantic", rows)
    hybrid = retrieval.search("parts", "hybrid", rows)
    assert "keyword" in hybrid["engine"] and "fallback" in hybrid["engine"]
    assert hybrid["results"] == retrieval.search("parts", "keyword", rows)["results"]


def test_keyword_is_literal_reads_all_rows_once_and_breaks_ties_by_source():
    rows = [
        page(9, "value: [2].*", doc="b"),
        page(3, "value: [2].*"),
        page(1, "value: 2 some other value"),
        page(2, "value: [2].*"),
    ]
    for order in [rows, reversed(rows)]:
        hits = retrieval.search("[2].*", "keyword", iter(order), limit=2)["results"]
        assert [(r["document_id"], r["page"]) for r in hits] == [("a", 2), ("a", 3)]


def test_phrase_beats_scattered_terms_and_shorter_coverage():
    rows = [
        page(1, "Adjustments: fees"),
        page(2, "Fees due because the transfer was late"),
        page(3, "Reversed Late\nFEES at close"),
        page(4, "Office hours"),
    ]
    result = retrieval.search("late fees", "keyword", rows)
    assert [r["page"] for r in result["results"]] == [3, 2, 1]
    assert result["results"][0]["snippet"] == "Reversed Late FEES at close"


@pytest.mark.parametrize(
    "q,mode,limit",
    [
        (" \t", "keyword", 10),
        ("a" * 301, "hybrid", 10),
        ("fees", "vector-ish", 10),
        ("fees", "semantic", 101),
        ("fees", "keyword", 0),
    ],
)
def test_rejects_invalid_requests_before_search(q, mode, limit):
    with pytest.raises(ValueError):
        retrieval.search(q, mode, [], limit=limit)


def test_keyword_ignores_empty_pages_and_unrelated_text():
    assert retrieval.search("47.30", "keyword", [page(1, ""), page(2, " \n"), page(3, "Supplies")]) == {
        "engine": "keyword",
        "results": [],
    }


def test_corrupt_weights_never_reach_the_model_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLENS_MODEL_DIR", str(tmp_path))
    monkeypatch.delenv("LEDGERLENS_DISABLE_SEMANTIC", raising=False)
    # Same size as the pinned tokenizer: existence/size-only verification is insufficient.
    (tmp_path / "tokenizer.json").write_bytes(b"x" * retrieval.MODEL_FILES["tokenizer.json"][0])
    with pytest.raises(retrieval.SearchUnavailable, match="fetch_search_model") as failure:
        retrieval.embed("private page")
    assert "private page" not in str(failure.value)
    (hit,) = retrieval.search("fees", "hybrid", [page(7, "overdue fees")])["results"]
    assert hit["page"] == 7
    monkeypatch.setenv("LEDGERLENS_DISABLE_SEMANTIC", "1")
    assert retrieval.embed("private page") is None
