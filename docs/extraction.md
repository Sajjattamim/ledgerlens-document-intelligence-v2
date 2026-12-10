# Invoice extraction and review rules

`ledgerlens.finance.extract_invoices(pages)` consumes the parser's numbered pages in order and yields one JSON-ready record per recognized invoice. The default is deterministic and offline. `provider=None` explicitly enforces offline operation even if the worker environment enables a provider. `validate(fields, line_items)` returns review findings (`code`, `field`, `message`); it does not edit the inputs.

## What constitutes evidence

- A non-null header field has a physical page number and a literal quote from that page. A spreadsheet fact additionally identifies its sheet (when applicable), source row, column and A1 cell. Line items carry evidence for each observed component. Normalization never replaces the original quote.
- Recognized layouts include labeled text, label/value pairs on adjacent lines, register rows, key/value sheets, delimited item tables and numbered telecom charges. Repeated printed invoice IDs can continue across pages. Register headers persist across blocks of the same sheet, not across sheets. Unlabeled boundaries, undelimited tables and arbitrary vendor layouts are not reliably recognized.
- Printed amount due outranks a generic total. Account, foundation-account and PO numbers are not invoice numbers. Prior balances, payments, current service charges, marketing prices, usage subtotals and combined fees/taxes are not substitutes for invoice fields. Masked years, ambiguous dates, missing tax and unsupported currency stay null. `$` alone is not `USD`. Competing equally ranked values remain unresolved. OCR evidence refers to the extracted transcription, not a guarantee that transcription was correct.
- Amounts are plain decimal strings, not binary floats. Explicit currency codes, unambiguous symbols, signs, accounting parentheses and grouped decimals are recognized. Commas grouping three digits follow the English thousands convention; a decimal comma is accepted where the grouping cannot mean thousands. Accompanying ISO date or midnight spreadsheet date values normalize to `YYYY-MM-DD`; slash dates with two plausible month/day orders are not guessed.

## Financial checks

Eight core fields are required; due date is optional. Rules flag missing or invalid values, invalid date order, excessive currency precision, mismatched currencies, printed line extensions, the line sum against subtotal, and subtotal plus tax against the printed total. Precision follows the supported currency's minor unit (for example JPY 0, USD 2, KWD 3 and CLF 4 decimal places). Line extensions use decimal `ROUND_HALF_UP`. Printed totals are compared exactly, not rounded to pass. Quantity and unit price can be absent on amount-only charge lines. No FX conversion, missing-tax inference, default-zero assumption or repair is applied. A mismatch is a reason for review: discounts, deposits, prior balances or incomplete itemization can explain it. Nothing here approves or initiates payment.

## Opt-in model adapter

For hosted **GPT-4.1**, see [the Azure Responses adapter](azure-gpt41.md). In that mode the model sees only candidate IDs, allowlisted labels, proposed field roles and layout hints. It never receives invoice values or source text, and the worker independently verifies selected evidence. The full-span adapter described below is a separate opt-in compatibility path, not the Azure configuration. Check the stored extraction method rather than assuming that a processed invoice used a particular model.

The worker reads only its dedicated configuration when `LEDGERLENS_LLM_ENABLED=1` (or `true`). Set `LEDGERLENS_LLM_BASE_URL` to an approved origin, optionally ending in `/v1`, and `LEDGERLENS_LLM_MODEL` to an explicit model. External endpoints require HTTPS and a service-specific `LEDGERLENS_LLM_API_KEY`; use an approved secret source. Endpoint/configuration never comes from a document. The sole cleartext exception is **exactly** `http://127.0.0.1:11434` for local Ollama. It requires and sends no key. Environment proxies and redirects are disabled. Loopback inside a container is that container, not its host.

For a one-process, fictional smoke test (run from the repository root with the local model already installed):

```sh
PYTHONPATH=backend LEDGERLENS_LLM_ENABLED=1 \
  LEDGERLENS_LLM_BASE_URL=http://127.0.0.1:11434 LEDGERLENS_LLM_MODEL=llama3.2:3b \
  .venv/bin/python -c 'from ledgerlens.finance import extract_invoices; r, = extract_invoices([{"number":1,"text":"FICTIONAL TEST INVOICE\nInvoice No: FICTION-17\nIssued by: Fable Signal Cooperative\nTotal: EUR 8.10"}]); print(r["provider"], r["fields"])'
```

The adapter sends only parsed text for the current invoice, never the original file, path, other invoices or spreadsheet register. **Text can still contain sensitive data.** Use only authorized destinations. It skips records over 8 physical pages or 12,000 characters rather than sending a partial invoice. There are no automatic request retries. It requests a strict JSON schema and treats document instructions as data. The local gate checks returned types, exact page and line boundaries, labeled field role, value normalization and conflicts; one unsupported claim discards the entire model response. The provider cannot overwrite rule-extracted values, generate line items, run calculations or initiate actions.

Direct records distinguish `requested_model` from the model name returned by the service (`null` if unreported). `augmented` means one or more fields were added; `corroborated` means only existing facts were confirmed. `refused`, `timeout`, `unavailable`, `invalid_response`, `ungrounded`, `no_facts`, `input_limit` and `configuration_error` retain the deterministic result. The record's `method` also distinguishes success from fallback for persisted records. An available model listing is **not** a successful inference.

## Verification

Run `.venv/bin/python -m pytest tests/test_finance*.py` from the checkout. Provider tests mock only the HTTP transport. To replay the public carrier PDFs through the parser and OCR offline as well, set `LEDGERLENS_TEST_CARRIER_DIR` to the directory containing the two pinned PDFs described in `evaluation/carrier_manifest.json`. Nothing downloads models or carrier PDFs during this test suite.
