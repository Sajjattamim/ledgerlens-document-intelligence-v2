# Local page search

Use **keyword** for an exact invoice number, amount or phrase; **semantic** for a paraphrase; **hybrid** when either kind of match is useful. Search runs on the LedgerLens host. Page text, queries and vectors are never sent to an external embedding service. Fetching the public model is a separate operator action, not something ingestion or search can trigger.

## Provision before ingesting

From the repository root, using the Python 3.12 environment in the [setup guide](../README.md):

```sh
export LEDGERLENS_MODEL_DIR="$PWD/model"
.venv/bin/python scripts/fetch_search_model.py
.venv/bin/python scripts/fetch_search_model.py --verify-only
```

The CLI uses only the standard library. `--model-dir PATH` overrides `LEDGERLENS_MODEL_DIR`; the default is `model/` in the checkout. Give the API and worker the **same** directory, readable but not writable by the runtime if possible. In Compose, use the dedicated writable setup volume before starting ingestion:

```sh
docker compose --profile tools run --rm model-setup --model-dir /models
docker compose --profile tools run --rm model-setup --model-dir /models --verify-only
```

The download is approximately 22.6 MiB. It requires no credentials, requests only the two files below from an immutable revision, and verifies byte length and SHA-256 **before** atomically replacing each file. A rerun reuses verified files without network access. `--verify-only` never downloads or repairs anything and exits nonzero for missing or corrupt files. For an air-gapped runtime, copy the verified directory from a connected machine and verify again at the destination. Model binaries do not belong in Git.

**Pinned model:** [Xenova/all-MiniLM-L6-v2 at `751bff37182d3f1213fa05d7196b954e230abad9`](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9), a quantized ONNX export of [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2), licensed Apache-2.0. Runtime package versions and wheel hashes are pinned in `backend/requirements.txt`.

| File relative to the model directory | Bytes | SHA-256 |
| --- | ---: | --- |
| `onnx/model_quantized.onnx` | 22,972,370 | `afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1` |
| `tokenizer.json` | 711,661 | `da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0` |

## What gets indexed and returned

The worker calls `ledgerlens.retrieval.embed(text)` for each nonblank page or sheet block. First use verifies both files and loads the tokenizer and CPU model once per process. The tokenizer reads at most the first 16,384 characters and the encoder takes the first 256 WordPiece tokens (including special tokens). Attention-mask mean pooling and L2 normalization produce a JSON list of **384 floats**. This is one vector per page, not a vector per paragraph. Keyword search covers the full text, including text beyond the encoder window.

A missing model, `LEDGERLENS_DISABLE_SEMANTIC=1`, or blank input produces `None` rather than a simulated vector. A present but corrupt model or a failed inference is an error. Installing the model later does not backfill completed pages: they remain keyword-searchable until their embeddings are rebuilt. When changing the model or encoder, re-embed the corpus; equal vector dimensions do not make two embedding spaces compatible.

`GET /api/v1/search?q=international%20airfare&mode=semantic&limit=10` uses the same `search(query, mode, rows, limit=30)` interface as the backend. The caller supplies authorized rows with `document_id`, `filename`, `page`, `label`, `text`, and optional `embedding`. Results contain the source identifiers, a plain-text `snippet`, and a `score`, not the full text or vector. `engine` reports the mode actually used.

| Mode | Ranking and availability |
| --- | --- |
| `keyword` | No model load. A case-insensitive whole phrase outranks a literal substring, then partial matches by distinct query-word coverage. Punctuation is literal, not a regex; whitespace can span lines. Snippets are taken around the match. |
| `semantic` | One local query embedding; positive cosine similarity against stored vectors. A paraphrase need not share any query words. Empty pages and unusable vectors are skipped. If the encoder is unavailable or no nonblank page is indexed, raises `SearchUnavailable` (HTTP 503). With a working encoder, an empty corpus returns no hits. Snippets show the start of the page, not a claimed matching quotation. |
| `hybrid` | 55% keyword score + 45% positive cosine. Pages without a vector can still match lexically. If no semantic scoring is possible, returns plain keyword results labeled `keyword (hybrid fallback)`. |

Queries are 1–300 characters, with a limit of 1–100 pages. Ties are ordered by document ID and numeric page. Scores rank pages within a search; they are **not probabilities**. Retrieval makes one pass over the supplied rows and keeps only the best `limit` hits. This is an exact scan, not an approximate nearest-neighbor index; latency grows with corpus size. Embeddings are derived from sensitive documents and should have the same access and backup controls as the source text.

## Verification

After provisioning, run `.venv/bin/python -m pytest -q tests/test_retrieval*.py` with `LEDGERLENS_MODEL_DIR` set to the verified directory. The real-model tests check vector dimension and normalization, paraphrase ranking, and hybrid ranking while blocking Python network connections. The tests do not download a model. With no configured or installed model the real-model tests skip; explicitly setting an incorrect model directory makes them fail rather than silently skip.
