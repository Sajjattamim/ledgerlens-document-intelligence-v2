# Processing operations

## Which action should I take?

- **A failed document:** request a retry after addressing the cause. The saved page/block count comes from this document’s committed pages, including when confirming an assistant retry. The worker reuses them rather than repeating OCR. An explicit `/resubmit` retry starts a fresh attempt budget; the assistant and legacy `/reprocess` paths retain the attempt count. A failed document that already has invoices requires operator review, not another authoritative extraction.
- **A completed document, including one flagged for review:** open the document, choose **Resubmit for processing**, and give a reason. A worker verifies the stored file's size and SHA-256, rereads it from page 1 using its current configuration, and publishes a **candidate**. The document stays completed. Original evidence, reviewed fields, invoice IDs, revisions, flags, search entries and saved comparisons are not replaced. If the candidate fails, the current record is still available.
- **A known field error:** correct the invoice with a reason instead. A recheck never applies its proposed values automatically or initiates a payment.

If a failed document already has invoice records, `/resubmit`, assistant retry confirmation and `/reprocess` all return `409` rather than queueing work that could replace reviewed data. Saved pages, invoices, revisions and history remain intact. Inspect the document and its history rather than submitting it again.

The resubmission dialog shows the requesting identity, reason, recorded stage, attempt, and page count. Candidate differences identify the invoice revision read during comparison. A correction made after that snapshot does not change the published differences. Records are paired by unambiguous original business identity, or by a unique source page span when there is no conflicting identity. Unmatched candidates and unmatched current records are reported, not treated as edits. Inspect the candidate’s page/cell quotations before making a correction. No field differences is not an accuracy score or a comparison of every line item.

## Reading the dashboard

**Processing matrix** reports a timestamped, transaction-consistent snapshot of the whole workspace. Format rows count documents once, independent of queue filters and pagination. Review flags overlap processing status; “need attention” is the union of failed and flagged documents. Candidate rechecks have their own counts, so repeatedly checking one file does not inflate intake. A retry is counted as document work, not a second job.

The active list shows up to 12 jobs, processing first, and reports how many were omitted. Stages, attempts, lease expiry and pages/blocks come from the database. A saved table block is not a physical page. Candidate counters mean *read during this attempt*, not saved authoritative pages. An expired lease means recovery is due, not that a worker has resumed. Total pages, percentage complete, remaining time and worker health are not inferred.

**Validating** means extraction has finished and the worker is checking the extracted records. It does not mean the checks passed or the invoices have been published. If no invoices were extracted, there is no validation stage; a completed document with no invoices is flagged for review.

The matrix polls while visible and online (3 seconds with active jobs; 15 seconds otherwise). **Pause updates** freezes automatic polling; **Refresh matrix** fetches on demand. Reduced-motion preferences default to paused. On a failed refresh the last successful timestamp and data remain labeled as stale; before the first success the matrix shows no counts.

## Stalls and recovery

The lease is an **inactivity budget** (15 minutes by default), not a maximum document duration. Stage transitions and completed pages, blocks or records renew it. A timer tick, a repeated counter, or a blocked OCR, provider or database call cannot renew it. An expired owner cannot save more pages, publish results or record a failure, even if no replacement has claimed the job yet.

The standalone Linux worker (`python -m ledgerlens.worker`) arms a process timer while processing a claimed job. If it stalls, the kernel terminates that worker. Recovery requires a working database and a worker available to claim the expired job. With one worker, its supervisor must restart it; a manually launched worker must be restarted manually. Embedded `run_one` callers use the same lease checks but **do not** install a timer or terminate their host process. If an embedded caller never returns, a replacement can take over once the lease expires and any database locks are released.

After expiry, the next claim resumes a document from saved pages; a candidate recheck restarts at page 1. On the next claim after the fourth lost lease, recovery marks the job failed. A failed candidate never changes the current document or its reviewed invoices.

## API and idempotency

All three routes are authenticated. Browser writes require the workspace origin and session CSRF token; integration credentials use the existing route ACL. Successful responses are `private, no-store`.

| Method and path | Integration scopes | Result |
| --- | --- | --- |
| `GET /api/v1/operations/matrix` | `documents:read` | `as_of`, document `summary`, `formats`, separate `rechecks`, `active_total`, `active_jobs` with recorded stage times. No invoice values, page text, reasons or lease tokens. |
| `GET /api/v1/documents/{id}/runs` | `documents:read` + `invoices:read` + `sources:read` | Current document status and paginated **explicit resubmissions**, newest first. Select a run with `run_id` (otherwise newest on that page). `limit` 1–50, `offset` ≥0; candidate `record_limit` 1–5 (default 1), `record_offset` ≥0. `result: null` means no published candidate, not zero records. Original and legacy attempts remain in document history. |
| `POST /api/v1/documents/{id}/resubmit` | `documents:reprocess` | JSON `{"reason":"Check the original after updating OCR packs"}`. `202` returns `document_id`, `run_id`, `kind` (`retry` or `recheck`) and the run’s actual `status`. A new request is queued, not completed. |

Give a single printable reason, 3–400 characters (trimmed). `X-Expected-Status: failed` or `completed` is an optional precondition; the UI sends it so a stale retry cannot become a recheck. Invalid input returns `422`, missing document or wrong-document run `404`, busy or changed state `409`.

- For safe replay, supply a **UUID `Idempotency-Key`**. The scope is **document + authenticated actor + key**. While the run is retained, resending the same key and trimmed reason returns `202`, the **same run ID** and its **current** status, even after completion/failure. A different reason with that key returns `409`. Replaying a receipt does not start work or re-evaluate the document status precondition.
- With a new key, a different actor, or **no key**, an active run or a queued/processing document returns `409`. Once work is terminal, a fresh eligible request (including an unkeyed retry of an old HTTP request) creates a **new** run. The reason alone is not an idempotency key. The UI does not automatically replay a failed write; an explicit retry of the same reason in the same dialog reuses its key. After reopening, inspect history before submitting again.
- Enqueue and audit are one transaction (SQLite immediate write transaction; PostgreSQL document row lock). A partial unique index permits only one active run per document. Candidate results publish atomically, bounded at 5,000 records, 512 KiB per reading and 8 MiB of readings per run, including validation findings. Exceeding a limit does not publish a partial result. Include run/candidate tables in private backups; repeated terminal rechecks intentionally accumulate history.

## Multilingual OCR on the worker

`LEDGERLENS_OCR_LANGUAGES` defaults to `eng`. Use one to four **distinct**, installed Tesseract pack codes, in the order desired, joined with `+` and no spaces: for example `eng+ben+spa+fra`. Codes are three lowercase ASCII letters optionally followed by `_` and 2–8 lowercase letters (e.g. `chi_sim`). `osd` and `equ` are not language selections. Empty values, option strings, filenames and paths are rejected. There is no per-upload command or language override.

Set **`TESSDATA_PREFIX` to the directory directly containing** `eng.traineddata`, `ben.traineddata`, etc. (not its parent or an individual file), or leave it unset for Tesseract’s system default. The worker account must have read access. For example, to inspect a private installation without processing a document:

```sh
TESSDATA_PREFIX=/path/to/tessdata tesseract --list-langs
```

Both inventory and recognition use the worker’s same environment. Missing packs or a model load failure fail that OCR reading explicitly; no silent English fallback, runtime downloads or remote OCR. A model being installed is not a quality guarantee. The parser still prefers readable native PDF text and preserves Unicode source quotations; spreadsheets do not use OCR. OCR reads the original language: it does not translate a bill, infer unsupported multilingual field labels, normalize ambiguous amounts by guessing a locale, or change the assistant’s response language. Review the original script, numbers, missing fields and citations, especially on mixed-script scans.

When automatic layout returns no text for a non-uniform image, the recognizer tries a single text block with the **same language packs and remaining page timeout**. This recovers some cropped labels without reinterpreting nonempty readings. A returned word can still be misspelled; compare it to the image rather than treating it as a verified supplier or amount.

**Local sample check:** Five synthetic PNGs were rendered and read through `iter_pages`, using each image's selected pack. The expected printed phrases were found in English, Bengali, Spanish and French, including the cropped Bengali label and a Bengali amount on a multi-line sample. On the latter, another word was misspelled. This verifies the parser path and the short-label fix, not general OCR accuracy, mixed-language accuracy, or the production worker configuration.
