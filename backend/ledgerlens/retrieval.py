"""Local page retrieval. Only the separate provisioning CLI uses the network."""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections.abc import Iterable, Mapping
from functools import lru_cache
from heapq import nsmallest
from pathlib import Path
from threading import Lock

MODEL_REPO = "Xenova/all-MiniLM-L6-v2"
MODEL_REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
DIMENSIONS = 384
# Relative upstream paths, exact byte lengths, and SHA-256 of the file contents.
MODEL_FILES = {
    "tokenizer.json": (711661, "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0"),
    "onnx/model_quantized.onnx": (
        22972370,
        "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    ),
}


class SearchUnavailable(RuntimeError):
    """Semantic inference cannot run with the local installation."""


class _ModelMissing(SearchUnavailable):
    pass


def model_directory() -> Path:
    """Resolve configuration at call time; never look up a model on the hub."""
    return Path(
        os.environ.get("LEDGERLENS_MODEL_DIR") or Path(__file__).resolve().parents[2] / "model"
    ).expanduser()


def verify_model_file(path: Path, size: int, sha256: str) -> None:
    try:
        if path.stat().st_size != size:
            raise SearchUnavailable(f"Model file has the wrong size: {path}")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
                raise SearchUnavailable(f"SHA-256 mismatch for model file: {path}")
    except FileNotFoundError as exc:
        raise _ModelMissing(f"Missing model file: {path}") from exc
    except OSError as exc:
        raise SearchUnavailable(f"Missing or unreadable model file: {path}") from exc


_load_lock = Lock()


@lru_cache(maxsize=1)
def _load_encoder(directory: Path):
    # Only cache verified model objects, never inputs, embeddings or failed loads.
    for name, (size, digest) in MODEL_FILES.items():
        verify_model_file(directory / name, size, digest)

    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(directory / "onnx/model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=256)
        tokenizer.no_padding()
    except Exception as exc:
        # Native wheels and tokenizer loaders expose several unrelated exception types.
        raise SearchUnavailable(
            "Cannot load the local encoder; check the backend runtime and model installation."
        ) from exc
    return tokenizer, session


def embed(text: str) -> list[float] | None:
    """Embed page or query locally; a disabled/absent model leaves the page unindexed."""
    if not text.strip() or os.getenv("LEDGERLENS_DISABLE_SEMANTIC", "").lower() in {"1", "true", "yes", "on"}:
        return None
    try:
        with _load_lock:  # Don't create duplicate native sessions on concurrent cold start.
            tokenizer, session = _load_encoder(model_directory().resolve())
    except _ModelMissing:
        return None
    except SearchUnavailable as exc:
        raise SearchUnavailable(
            "Local encoder could not be loaded. Verify backend dependencies and run scripts/fetch_search_model.py."
        ) from exc

    import numpy as np

    try:
        tokens = tokenizer.encode(text[:16384])
        mask = np.asarray([tokens.attention_mask], dtype=np.int64)
        inputs = {
            "input_ids": np.asarray([tokens.ids], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.asarray([tokens.type_ids], dtype=np.int64),
        }
        (hidden,) = session.run(["last_hidden_state"], inputs)
    except Exception:  # noqa: BLE001 -- native errors have no common base and may contain user input.
        raise SearchUnavailable(
            "Local inference failed. Check the backend runtime or use keyword search."
        ) from None
    pooled = np.average(np.asarray(hidden)[0], weights=mask[0], axis=0)
    norm = np.linalg.norm(pooled)
    if pooled.shape != (DIMENSIONS,) or not np.isfinite(norm) or norm == 0:
        raise SearchUnavailable("Local model produced an invalid embedding.")
    return (pooled / norm).tolist()


class _Keywords:
    """Compile literal user text once, not once per page. All offsets refer to the source."""

    def __init__(self, query: str):
        literal = r"\s+".join(re.escape(word) for word in query.split())
        self.literal = re.compile(literal, re.IGNORECASE)
        left = r"(?<!\w)" if re.match(r"\w", query[0]) else ""
        right = r"(?!\w)" if re.match(r"\w", query[-1]) else ""
        self.whole = re.compile(left + literal + right, re.IGNORECASE)
        terms = set(re.findall(r"\w+", query.lower()))
        self.count = len(terms)
        self.terms = re.compile(r"\b(?:" + "|".join(sorted(terms)) + r")\b", re.IGNORECASE) if terms else None

    def match(self, text: str) -> tuple[float, int]:
        if hit := self.whole.search(text):
            return 1.0, hit.start()
        if hit := self.literal.search(text):
            return 0.85, hit.start()
        if not self.terms:
            return 0.0, 0
        seen = set()
        start = 0
        for hit in self.terms.finditer(text):
            if not seen:
                start = hit.start()
            seen.add(hit.group().lower())
            if len(seen) == self.count:
                break
        return 0.7 * len(seen) / self.count, start


def _snippet(text: str, position: int) -> str:
    width = 256
    start = max(0, min(position - 64, len(text) - width))
    end = start + width
    excerpt = " ".join(text[start:end].split())
    return ("…" if start else "") + excerpt + ("…" if end < len(text) else "")


def _cosine(query_unit: list[float], stored: object) -> float | None:
    if not isinstance(stored, list) or len(stored) != DIMENSIONS:
        return None
    if any(type(value) not in (int, float) for value in stored):
        return None  # In particular, JSON booleans are not numeric coordinates.
    try:
        norm = math.hypot(*stored)
        if not norm or not math.isfinite(norm):
            return None
        cosine = math.sumprod(query_unit, stored) / norm
    except (OverflowError, TypeError, ValueError):  # Incompatible/malformed persisted JSON.
        return None
    return max(-1.0, min(1.0, cosine)) if math.isfinite(cosine) else None


def search(query: str, mode: str, rows: Iterable[Mapping], limit: int = 30) -> dict:
    """Rank a single pass over authorized page rows; never re-embed the corpus at query time."""
    query = query.strip()
    if not query or len(query) > 300:
        raise ValueError("Enter a search query of 1–300 characters.")
    if mode not in {"keyword", "semantic", "hybrid"}:
        raise ValueError("Unknown search mode.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Search limit must be an integer from 1 to 100.")

    query_vector = None
    if mode != "keyword":
        try:
            query_vector = embed(query)
        except SearchUnavailable:
            if mode == "semantic":
                raise
        if query_vector is None and mode == "semantic":
            raise SearchUnavailable(
                "Local semantic search is disabled or not installed. Enable it and run scripts/fetch_search_model.py."
            )
    keywords = _Keywords(query) if mode != "semantic" else None
    saw_text = saw_vector = False
    lexical_weight = 0.55

    def candidates():
        nonlocal saw_text, saw_vector
        for row in rows:
            text = row["text"]
            if not text or text.isspace():
                continue
            saw_text = True
            lexical, position = keywords.match(text) if keywords else (0.0, 0)
            semantic = _cosine(query_vector, row.get("embedding")) if query_vector is not None else None
            if semantic is not None:
                saw_vector = True
            score = lexical
            if mode == "semantic":
                score = semantic or 0.0
            elif query_vector is not None:
                score = lexical_weight * lexical + (1 - lexical_weight) * max(0.0, semantic or 0.0)
            if score > 0:
                yield {
                    **{k: row[k] for k in ("document_id", "filename", "page", "label")},
                    "snippet": _snippet(text, position),
                    "score": score,
                }

    hits = nsmallest(limit, candidates(), key=lambda hit: (-hit["score"], hit["document_id"], hit["page"]))
    engine = mode
    if mode == "semantic" and saw_text and not saw_vector:
        raise SearchUnavailable(
            "No indexed page embeddings. Use keyword search or rebuild the page embeddings with the model enabled."
        )
    if mode == "hybrid" and (query_vector is None or (saw_text and not saw_vector)):
        engine = "keyword (hybrid fallback)"
        if query_vector is not None:
            for hit in hits:
                hit["score"] /= lexical_weight
    return {"engine": engine, "results": hits}
