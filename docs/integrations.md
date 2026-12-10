# Integration Center

Open **Integrations** (`/integrations`) in the signed-in workspace. The base URL on this page is your workspace origin plus `/api/v1`. The key list, scopes, audit and event preview come from the LedgerLens API. Copying a recipe or previewing an event does not run a workflow.

**There is no native OAuth connector, connected mailbox or configured CRM destination.** LedgerLens accepts requests; it does not poll a mailbox, subscribe to a provider, push webhooks, send email, write CRM records or submit payments. A workflow owner must configure and authorize any external source or destination separately. The examples below stop at a local mapping or review step.

## Issue, test and rotate a key

1. The API operator sets `LEDGERLENS_INTEGRATION_ADMINS` to a comma-separated list of **existing** account names in the API process environment. An empty list grants no key-management rights. Ordinary signed-in operators can see the recipes and event preview, not the key register, audit or mutation controls. A machine key cannot manage other keys.
2. An authorized operator chooses **Create key**, names the workflow, selects the minimum scopes and sets a mandatory expiry of **1–90 days**. Use a separate key for each workflow and environment. A name, scope list and expiry describe an inbound credential, not a verified provider connection.
3. In the one-time dialog, use **Copy key**, or **Show key** for manual copying. Store it in the connector’s credential vault. **Test connection** sends `GET /api/v1/integrations/whoami` to LedgerLens only, with the new Bearer key and **without cookies**. `200` with the matching key ID verifies the credential, not a CRM or mail account. This check needs no additional scope. Closing the dialog or reloading discards the secret; it cannot be recovered from the list. Clear your clipboard after storing it.
4. To rotate, choose **Issue replacement** on the old key. Check the proposed scopes and expiry, issue it, and test it. Switch the workflow’s secret binding, then run `whoami` from the workflow against the same HTTPS origin. Only after confirming the replacement works, choose **Revoke** on the **old prefix** and confirm. Revoking is immediate and irreversible. There is no automatic swap, grace period or renewal. For a compromised key, revoke immediately rather than waiting for cutover.

Browser management uses the workspace’s cookie and CSRF protection. Automation uses only `Authorization: Bearer {{ledgerlens_key}}`. Do not give a workflow a reviewer password, cookie, CSRF token or Azure/model credential. Never paste a real key into a recipe, chat, URL, source file, command history, screenshot, shared clipboard or execution log. Restrict access to workflow run history and redact authentication headers and invoice bodies. Do not follow redirects or derive request destinations from email, invoice fields, source URLs, or event data.

### Request reference

Paths below are relative to the workspace API base. Use a fixed HTTPS origin outside loopback.

| Request | Access | What to consume |
| --- | --- | --- |
| `GET /integrations/keys` | Signed-in browser | Admins see all active keys first, followed by a page of expired or revoked keys. Other reviewers get an empty `keys` list and no count or cursor. No secret is returned. |
| `POST /integrations/keys` | Admin session + CSRF | JSON `name`, `scopes`, `expires_in_days`. `201` returns `key` metadata and `secret` **once**. |
| `POST /integrations/keys/{id}/revoke` | Admin session + CSRF | `key.revoked_at`. Never retry an unconfirmed creation automatically; refresh the list and revoke an orphaned key first. |
| `GET /integrations/audit` | Admin session | `entries[]` identifies the event, operation, key, actor and time. A request entry is not proof that a downstream write succeeded. |
| `GET /integrations/whoami` | Valid Bearer only | Public key metadata: ID, prefix, scopes, issuer, expiry and usage times. A signed-in cookie is not a valid test. |
| `GET /integrations/events?after=0&limit=100` | `events:read` for a machine | `events[]` has `id`, `document_id`, `stage`, `at`; `next_cursor` and `has_more` control pagination. No filenames, amounts, recipients or extracted text. |
| `POST /documents` | `documents:upload` | Multipart file parts named `files`. `202` returns `documents[]` with an `id` and `duplicate` for each part; `202` does **not** mean extraction succeeded. |
| `GET /documents/{id}/status` | `documents:read` | `status`, `stage`, `needs_review`, `error` and processing counts. |
| `GET /documents/{id}/results` | `invoices:read` | `invoices[]`, including `id`, `version`, current `fields` and `issues`; may contain multiple records or none. |
| `PATCH /invoices/{id}` | `invoices:correct` | Without `invoices:read`, returns only `id`, `version`, and normalized new values in `changes` for submitted fields that changed. The full invoice and revision history require `invoices:read`. |
| `POST /documents/{id}/reprocess` | `documents:reprocess` | Requeues a failed document. Without `documents:read`, returns only `id` and `status`; saved pages are retained. |
| `GET /search` | `search:read` | Source matches include snippets. Keyword and hybrid searches include matches on reviewer-corrected invoice fields only with `invoices:read`. |

The full document detail (`GET /documents/{id}`) needs **both** `documents:read` and `invoices:read`. The recipes use narrower status/results endpoints. They do not need page/preview (`sources:read`), search, correction, reprocessing or reconciliation permissions. The form displays the server’s current scope catalog.

**Key register pagination:** For an administrator, the first `active_count` items in `keys` are all unrevoked, unexpired keys on every page. `inactive_limit` controls only the history page size (default 25, range 1–100). Pass `next_inactive_cursor` unchanged as `inactive_cursor` on the next request; `null` means there is no next page. The Integration Center shows 10 inactive keys per page. You do not have to page through history to revoke an active key.

## Portable recipes

The `.http` files are the same text the UI previews and downloads. These are manual request sequences, **not** native Make blueprints, Zaps, n8n workflow JSON or Power Automate solution packages. Read them offline, or translate each request into an HTTP action. Bind `base` to the verified workspace API, `ledgerlens_key` to a private secret, and `document_id` to the **API-returned** ID, not the attachment filename. Send individual requests in order, after checking the prior response. The supplied `.invalid` host cannot be a real deployment. Never use a public webhook inspector with workspace data.

| Recipe | Start and finish | Minimum scopes |
| --- | --- | --- |
| [CRM](../examples/integrations/crm.http) | Poll for completed/corrected events; prepare one revision-checked upsert per invoice. No CRM write. | `events:read`, `invoices:read` |
| [Email](../examples/integrations/email.http) | Start with a saved attachment; upload bytes, wait for completion and stage a review note. No mailbox access or reply. | `documents:upload`, `documents:read`, `invoices:read` |
| [Make](../examples/integrations/make.http) | HTTP multipart File → Iterator over receipts → status check → results Iterator. Keep scheduling and destinations off. | `documents:upload`, `documents:read`, `invoices:read` |
| [Zapier](../examples/integrations/zapier.http) | Schedule → authenticated GET → filter completed/corrected → stage records. Checkpoint only after the page finishes. Do not publish. | `events:read`, `invoices:read` |
| [n8n](../examples/integrations/n8n.http) | Manual binary input → HTTP Request (Form-Data) → Split Out → Switch/Wait → Edit Fields. Leave workflow inactive. | `documents:upload`, `documents:read`, `invoices:read` |
| [Power Automate](../examples/integrations/power-automate.http) | Recurrence → HTTP → Parse JSON → sequential Apply to each → Compose. Keep flow off; enable secure inputs/outputs when configuring. | `events:read`, `invoices:read` |

### Attachment intake

Start with a real, authorized local attachment. The manual HTTP recipe uses a file-inclusion directive (`< ./invoice.pdf`); if your client does not support that syntax, select the PDF in its multipart file picker instead. Do not send the directive as literal content. In a workflow builder, map the filename and **original binary content** and let the HTTP module construct the multipart boundary. Do not POST a file URL, message JSON, or base64 text in a JSON body. PDF, JPEG, PNG, TIFF, XLS/XLSX and CSV are supported. Current limits are 12 files per request, 32 MiB per file and 64 MiB per request including multipart overhead.

Keep a mapping from source `(message ID, attachment ID)` to each LedgerLens document ID. Identical bytes get the existing ID with `duplicate: true`; do not discard that receipt. `queued` and `processing` are nonterminal. For example, wait 2, 4, then 8 seconds, cap subsequent waits at 30 seconds, and stop at a five-minute deadline. Retain the ID for a later run instead of uploading again. On `failed`, send the ID to operator review; do not automatically reprocess. On `completed`, fetch results, check `needs_review`, and inspect **every** invoice’s issues. Empty results or unresolved issues belong in review, not a destination action.

### Cursor and upsert handling

Keep one durable cursor per workspace and workflow, independent of the credential; rotation must not reset it. Start with `after=0`; this includes the available backlog. `after` is an **exclusive numeric delivery ID**, not a timestamp, invoice ID or document ID. The preview has its own temporary cursor and cannot consume another client’s events.

1. Read a page (limit 1–200), processing events in delivery order. For `completed` and `corrected`, fetch the document’s current `/results`. Route `failed` to review. Other stages can be recorded as intentionally skipped. The event contains no invoice payload.
2. Stage each eligible invoice by `(workspace, invoice.id)`. Store its `version`. Apply only a newer version, not another insert for each delivery; a delayed event can lead to the latest revision. Deduplicate deliveries by `(workspace, event.id)` and do not advance past an unhandled row. Record a held item durably for review before considering it handled.
3. Commit the page’s `next_cursor` only after **all** its work is durable. Retry the old cursor on failure. A crash after saving a row but before saving the cursor must be harmless. If `has_more` is true, drain the next page with a bounded page/time budget; otherwise wait for the next scheduled run. Keep the cursor when `events` is empty. Serialize runs, or use conditional checkpoint updates to avoid racing another run.

For a draft CRM row, map `invoice.id` → external ID, `version` → source revision, `fields.invoice_number` → invoice number, `fields.supplier_name` → supplier, and `fields.currency` + `fields.total` → currency and amount. Missing is not zero. Preserve decimal strings and do not infer an account from supplier name alone. In a review notification, use a configured recipient and authenticated workspace document link, not an email address or link found in the source. A clean extraction is not payment authorization or approval to release private data.

### Failure handling

- `401`: stop and check expiry, revocation and the secret binding. Never log or echo the header. `403`: check that the request uses one authentication method, the right scopes, and an authorized account for management. Do not grant every scope to fix an error.
- `413`, `415`, `422`: correct size, type, multipart field name or input; do not retry unchanged. `404`: check the ID and fixed workspace base. `409` on key creation: inspect the active key inventory.
- `429`: wait for `Retry-After` (seconds). For transient network or `5xx` errors on reads, use bounded exponential backoff with jitter; preserve the cursor or receipt on exhaustion. Never blindly replay a destination write.
- An upload that receives `503` with `Retry-After` because both intake slots are busy was not admitted. Wait at least that many seconds before retrying the same attachment; keep its source ID for deduplication.

## Verify locally

Run from `frontend/` using the project’s isolated Playwright fixture and installed backend/browser dependencies:

```sh
LEDGERLENS_INTEGRATION_ADMINS=ui-reviewer npm run test:ui -- integrations.spec.ts
LEDGERLENS_INTEGRATION_ADMINS='' npm run test:ui -- integrations.spec.ts -g 'real operator permission'
```

The allowlist must be in the API process environment **before** startup. These commands use a disposable account and SQLite database; do not point them at an existing workspace. The suite checks the local API, not a provider account. Screenshots, video and traces are disabled for these tests; they never reveal/copy a real token or compare it in an assertion.
