# Private originals: what an upload receipt guarantees

A `202` for a new document means its original is on disk **before** a worker can see its queue row. This assumes a durably provisioned private uploads directory, a filesystem that honors file and directory `fsync`, and durable database commits. The database and filesystem are not one transaction.

1. After authentication, the API admits at most two uploads at a time per API process. It enforces the 32 MiB per-file limit before a multipart spool can exceed it, and a separate 64 MiB limit on the entire request including overhead. When both slots are busy, a new upload gets `503` with `Retry-After`, without opening another spool. Accepted parts are copied to private `.upload-*` staging files in the uploads directory, hashed, flushed and synced. Spools are closed before their slot is released. Multiple API processes need a combined temporary-storage budget.
2. In one database transaction it reserves new SHA-256 digests in ascending order. This prevents overlapping PostgreSQL batches from holding each other's next digest. SQLite serializes writers. For each new digest the API renames its staged file to `<document UUID>.<canonical format>` in the same directory and records the queued event. The submitted filename is metadata, never the storage path.
3. After the last rename, the API syncs the uploads directory, then commits. Duplicates reuse the existing ID, original and job. Receipts stay in multipart order; for identical new parts in a batch, the first occurrence supplies the name and the rest are marked `duplicate`.

## Same bytes, different extension

The digest identifies bytes, not a filename. Before reserving a digest, staging rejects a declared format that contradicts a recognized PDF, image, ZIP (XLSX) or OLE (XLS) header. The whole batch gets `415`, so a later correctly named submission can still create the row. A matching or unrecognized header is **not** a validation result: parsing still belongs to the worker, including for corrupt inputs. Text CSV has no reliable identifying signature; an ambiguous file can still be submitted under the wrong extension.

If an older failed row already claimed the bytes with the wrong format, renaming and resending those bytes does not change the row, and retrying it uses the same stored format. Preserve the original, processing history and any reviewed records. Have the source owner supply a verified, corrected export with different bytes, ingest it as a new document, and cross-reference the two IDs in the private case record. Do not delete the old row, rename its UUID file or edit its digest/format to force a retry.

## Failure and retry

Before commit, a write, rename, event or sync failure aborts the batch. The handler cleans up its staged files and any finals it just published, not existing originals. Cleanup is best effort: a crash or storage failure can leave private files without rows.

Once commit has been attempted, an error is **not** proof of rollback: the database may have committed before the connection failed. The handler retains the finals even if it cannot return a receipt. Retrying the same bytes either returns the committed ID as a duplicate or creates a new document if the first transaction rolled back. In the latter case an unreferenced UUID file may remain. There is no automatic deletion of such files.

## Read-only inventory after an interruption

Use a consistent private backup of the database **and** the uploads directory, or quiesce writers and wait for in-flight transactions to finish before inspecting the pair. A live directory listing and a separately timed database query can misidentify an in-flight rename as an orphan.

- In a read-only transaction, run `SELECT id, format, bytes, sha256 FROM documents`. Build the expected basename from each validated UUID and canonical format (`pdf`, `jpg`, `png`, `tiff`, `xlsx`, `xls`, `csv`). Do not use `filename`.
- List only the top level of the private directory. For expected regular files, compare byte count and SHA-256 with the row. Report missing or mismatched originals separately. Do not follow symlinks; flag unexpected entries for investigation.
- A final UUID name with no row is an **orphan candidate**; `.upload-*` names are staging candidates, not documents. Report them privately. Do not unlink files, create replacement rows, or change statuses in this inventory. Investigate against a consistent backup before any operator action. Restore a missing original only from bytes verified against its authoritative row.

## Regression check

From the checkout root, run `.venv/bin/python -m pytest -q tests/test_ingest_durability.py`. It defaults to temporary SQLite and private files. In the checkout's opt-in, isolated PostgreSQL test cluster, the same tests also force overlapping digest inserts on independent connections. No live database is required.
