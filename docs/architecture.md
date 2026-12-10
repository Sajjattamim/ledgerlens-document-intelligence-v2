# Architecture and data model

```mermaid
flowchart LR
  U[Finance reviewer: browser session] -->|HTTPS| G[Caddy: public entry, protected workspace]
  K[Authorized workflow: scoped key] -->|HTTPS| G
  G --> N[Next.js workspace]
  G --> A[FastAPI /api/v1]
  A -->|write original + hash| F[(Private files)]
  A -->|enqueue, revisions, comparison| D[(PostgreSQL)]
  W[Python process: claim with lease] --> D
  W --> F
  W --> P[PDFium / Tesseract / spreadsheet readers]
  P --> I[Evidence-linked extraction, Decimal validation]
  I -->|optional: candidate IDs and layout, never authoritative values| L[Evidence-ID selector, local or approved hosted provider]
  W --> M[Local sentence embedding model]
  W -->|pages, records, flags and vectors| D
  A -->|authenticated raster preview or page text| U
```

```mermaid
erDiagram
  DOCUMENTS ||--o{ PAGES : contains
  DOCUMENTS ||--o{ INVOICES : yields
  DOCUMENTS ||--o{ EVENTS : records
  INVOICES ||--o{ REVISIONS : preserves
  INVOICES ||--o{ RECONCILIATIONS : left_version
  INVOICES ||--o{ RECONCILIATIONS : right_version
  DOCUMENTS ||--o{ PROCESSING_RUNS : requested
  PROCESSING_RUNS ||--o{ PROCESSING_CANDIDATES : compares
  BROWSER_SESSIONS ||--o| ASSISTANT_PROPOSALS : binds
  INTEGRATION_KEYS ||--o{ INTEGRATION_KEY_AUDIT : records
  EVENTS ||--o| INTEGRATION_FEED : delivered
```

The core schema is in `backend/ledgerlens/db.py`; the integration, assistant and processing modules register their own tables on the same metadata. `docs/schema-postgres.sql` is the generated DDL. Document IDs are UUIDs. The original SHA-256 has a unique constraint. `(document_id, number)` is unique in `pages`. Invoice fields and line items use structured JSON; amounts travel as decimal strings, not floating-point values. Each revision records actor, reason, timestamp and changed before/after fields. A stored comparison snapshots values and both revision numbers. Native initialization is serialized under a PostgreSQL transaction-level advisory lock; Compose provisions separate runtime roles and runs schema setup before the services start.

## Processing guarantees and boundaries

- A successful multipart upload returns 202 only after the new original and its directory entry have been synced and the database transaction committed. An uncertain commit keeps the bytes rather than risking data loss. See [private originals](originals.md) for restoration and orphan checks.
- The SQL queue avoids a transaction across Redis and PostgreSQL. A worker claims eligible work with `FOR UPDATE SKIP LOCKED` on PostgreSQL; SQLite serializes claim operations. Only actual progress renews a lease. Expired owners cannot publish, and the supervised standalone worker stops if processing stalls. Failed documents with no published invoices can be retried; a completed document can receive a separate candidate recheck without replacing reviewed data.
- Native pages are checkpointed in batches of ten; the first page and OCR pages are checkpointed immediately. Recovered attempts reuse committed pages. Invoices appear atomically at completion; validation status is independent of processing success.
- `original_fields` and evidence preserve machine readings. Corrections update a separate `fields` copy with a version precondition. Duplicate business identities are flagged on both records. Manual comparisons report match, mismatch or incomplete and never overwrite either source.
- The first release directly compares embeddings kept with page rows; it does not pretend to provide a production ANN index, unlimited throughput, or a workload SLA. Move to a vector index and queue telemetry when measured corpus growth warrants it. A text-native 1,000-page result does not imply the same throughput for 1,000 scans.
- The local API, worker and frontend can be exercised independently of Docker. Production requires HTTPS, monitored disk space, tested private backups, an access/removal procedure, and operational ownership. The demo has one shared workspace, not a permission boundary between customers.
