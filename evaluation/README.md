# Reproduce the evaluation

The shipped fixtures are invented financial documents, not real customer records. The manifest pins 16 valid inputs across the seven supported formats, 3 intentionally corrupt controls, and labeled comparisons. Keep the labeled cases separate from external public samples when reporting accuracy.

From the repository root with the Python development environment installed:

```sh
export PYTHONPATH="$PWD/backend:$PWD" OMP_THREAD_LIMIT=1 LEDGERLENS_LLM_ENABLED=0
.venv/bin/python -m evaluation.benchmark --out evaluation/runs/regression
.venv/bin/python -m evaluation.stress --pages 1000 --out evaluation/runs/native-stress.json
```

The benchmark reads the pinned fixture bytes and measures parsing, deterministic extraction and validation. A successful parse does not imply correct fields. `evaluation.json` contains processing success and failure, field-level scores, timings and comparison results. Undefined rates are not counted as 100%. Native text stress does not measure 1,000 pages of scanned OCR. The prebuilt [aggregate report](../reports/evaluation.json) is from a real run on the distributed synthetic/corrupt fixtures; it excludes raw per-document evidence and does not represent deployed throughput or hosted model quality.

## External public source checks

```sh
.venv/bin/python -m evaluation.carriers --dest "$HOME/.cache/ledgerlens/carrier-examples"
.venv/bin/python -m evaluation.carriers --dest "$HOME/.cache/ledgerlens/carrier-examples" --verify-only
.venv/bin/python -m evaluation.benchmark --carrier-dir "$HOME/.cache/ledgerlens/carrier-examples" --out evaluation/runs/with-carriers
```

The opt-in downloader retrieves two official AT&T example PDFs and verifies their hashes and lengths. They are not bundled. The public manifest includes independent normalized values, expected abstentions, physical page numbers and official source links; it does not redistribute the source-page quotations. The optional financial regression also validates literal evidence against the reader’s own verified copy of the PDF. These two examples are not an estimate of performance across carriers. The SQL-backed upload/worker/review loop, semantic retrieval and Azure integration each have separate tests.

For a cross-format demo, compare `fixtures/demo/service-invoice.pdf` with `fixtures/demo/service-register.xlsx`. The two synthetic totals differ by USD 5.00. The separate [`training` package](../docs/fine-tuning.md) prepares a different synthetic task and does not train or deploy a model.
