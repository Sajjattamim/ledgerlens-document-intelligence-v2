# AI assistance and model boundaries

This implementation was written with AI coding assistance, including parallel development of parsing, extraction, retrieval, the Next.js interface, test fixtures and operator documentation. It is not represented as unaided work by the repository owner. Execution evidence is recorded separately from intended behavior.

Development instructions, summarized without private account details:

- Implement real parsers for the seven requested file types, protect worker resources, and keep evidence by page or worksheet. Test scanned content using a real OCR engine.
- Extract only visible invoice fields; preserve uncertainty. Keep account numbers separate from invoice numbers and the amount due separate from current-cycle charges. Validate and reconcile with deterministic decimal arithmetic.
- Build an authenticated Next.js review workspace against a Python/PostgreSQL API; implement versioned corrections without overwriting originals, and show actual progress.
- Generate labeled fictional documents. Evaluate official public carrier examples separately. Record errors, timings, test results and the limits of those measurements.

The versioned extraction prompts are `prompts/invoice-extraction-v1.txt`, `prompts/evidence-selection-v1.txt` and `prompts/azure-field-roles-v1.txt`. The optional consent-based assistant's separate classifier instruction is in `backend/ledgerlens/assistant_model.py`. OCR, the semantic encoder, deterministic rules and optional generative extraction are different components; a rules/keyword pass is not an LLM or embedding run. Neither OCR nor the language model has a payment tool. Synthetic test values and published carrier samples are not customer liabilities, proof of settlement, or model-generated production metrics.
