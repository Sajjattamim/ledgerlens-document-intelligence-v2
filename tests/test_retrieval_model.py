"""Exercise the pinned real encoder, never a fake embedding or network download."""

import json
import math
import os
import socket

import pytest
from ledgerlens import retrieval


@pytest.fixture(autouse=True)
def offline_model(monkeypatch):
    if not os.getenv("LEDGERLENS_MODEL_DIR") and not retrieval.model_directory().exists():
        pytest.skip("Provision the model or set LEDGERLENS_MODEL_DIR to run real inference")
    monkeypatch.delenv("LEDGERLENS_DISABLE_SEMANTIC", raising=False)

    def no_network(*args, **kwargs):
        pytest.fail("Inference must not open a network connection")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)


def test_real_encoder_returns_reproducible_json_unit_vectors_with_semantic_signal():
    text = "A passenger purchased a plane ticket for a flight overseas."
    vector = retrieval.embed(text)
    assert isinstance(vector, list) and len(vector) == 384
    assert all(type(x) is float and math.isfinite(x) for x in vector)
    assert math.hypot(*vector) == pytest.approx(1.0, abs=1e-5)
    assert json.loads(json.dumps(vector, allow_nan=False)) == retrieval.embed(text)
    related = retrieval.embed("international airfare")
    unrelated = retrieval.embed("office furniture and wooden shelving")
    assert math.sumprod(vector, related) > math.sumprod(vector, unrelated) + 0.15


def test_semantic_finds_a_paraphrase_and_hybrid_also_finds_unindexed_exact_text():
    texts = [
        "Wooden desks, bookcases and office shelving.",
        "A passenger purchased a plane ticket for a flight overseas.",
        "International airfare",
    ]
    rows = [
        {
            "document_id": "trip",
            "filename": "travel.pdf",
            "page": n,
            "label": f"Page {n}",
            "text": text,
            "embedding": retrieval.embed(text) if n != 3 else None,
        }
        for n, text in enumerate(texts, 1)
    ]
    q = "international airfare"
    result = retrieval.search(q, "semantic", iter(rows), limit=1)
    (hit,) = result["results"]
    assert "semantic" in result["engine"] and hit["page"] == 2
    assert hit["score"] == pytest.approx(math.sumprod(retrieval.embed(q), rows[1]["embedding"]), abs=1e-5)
    assert hit["snippet"] == texts[1]
    combined = retrieval.search(q, "hybrid", iter(rows), limit=2)
    assert "hybrid" in combined["engine"] and "fallback" not in combined["engine"]
    assert [r["page"] for r in combined["results"]] == [3, 2]


def test_search_skips_invalid_stored_json_and_uses_cosine_not_vector_magnitude():
    q = "international airfare"
    reference = retrieval.embed(q)
    assert reference is not None
    valid = [9 * value for value in reference]
    # A nonzero Boolean feature would score positively if mistaken for a coordinate.
    pos = max(range(384), key=reference.__getitem__)
    invalid = [
        None,
        [],
        "[]",
        {},
        [i == pos for i in range(384)],
        [float("nan")] * 384,
        [float("inf")] * 384,
        [0] * 384,
        ["0"] * 384,
        [[0]] * 384,
    ]
    rows = [
        {
            "document_id": "x",
            "filename": "x.csv",
            "page": n,
            "label": "Rows",
            "text": "Airfares",
            "embedding": vec,
        }
        for n, vec in enumerate([valid, *invalid], 1)
    ]
    (hit,) = retrieval.search(q, "semantic", iter(rows))["results"]
    assert hit["page"] == 1 and hit["score"] == pytest.approx(1.0)


def test_unindexed_corpus_is_reported_instead_of_serving_fake_semantic_hits():
    rows = [{"document_id": "x", "filename": "x.csv", "page": 1, "label": "Rows", "text": "Receipt"}]
    with pytest.raises(retrieval.SearchUnavailable, match="keyword search"):
        retrieval.search("receipt", "semantic", rows)
    result = retrieval.search("receipt", "hybrid", rows)
    assert "fallback" in result["engine"]
    assert result["results"] == retrieval.search("receipt", "keyword", rows)["results"]
    assert retrieval.search("receipt", "semantic", [])["results"] == []


def test_local_inference_errors_do_not_leak_text_or_break_hybrid(monkeypatch):
    from onnxruntime import InferenceSession

    private = "private query: customs fees"

    def unavailable(*args, **kwargs):
        raise RuntimeError(private)

    monkeypatch.setattr(InferenceSession, "run", unavailable)
    with pytest.raises(retrieval.SearchUnavailable) as failure:
        retrieval.search(private, "semantic", [])
    assert private not in str(failure.value)
    assert "fallback" in retrieval.search(private, "hybrid", [])["engine"]


def test_embedding_is_bounded_without_shortening_full_text_keyword_search():
    prefix = "paper " * 300
    text = prefix + "Inv-130"
    assert retrieval.embed(prefix) == retrieval.embed(text)
    row = {"document_id": "x", "filename": "x.pdf", "label": "Page 1", "page": 1, "text": text}
    (hit,) = retrieval.search("inv-130", "keyword", [row])["results"]
    assert "Inv-130" in hit["snippet"]
