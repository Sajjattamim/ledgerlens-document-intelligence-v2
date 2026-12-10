# Workspace assistant

Open **Assistant** in the signed-in workspace. **Queue summary** reads current counts. **Review flags** lists up to six flagged documents. Type `find: filename` to look up a filename, or open a document and choose **This document** for its status and up to six invoice records. Source links lead to the local document view. For full text, evidence, or a record beyond the first six, use Search or Document review.

Replies, proposal summaries and write receipts support English, বাংলা (Bengali), Español, and Français. **Auto** uses the typed message; choose a language explicitly for short or ambiguous messages. Filenames, invoice numbers, amounts and user-provided values are not translated. The chat does not calculate amounts or infer missing fields.

## What stays local

Opening the panel, selecting a shortcut, looking up a record, and preparing, cancelling or confirming a change require **no model call**. Local interpretation and workflow replies remain available without a provider. The assistant does not embed a third-party widget, render model HTML, open arbitrary URLs, or store conversation history in the database, browser storage or URLs. Closing it or leaving the page clears the in-memory conversation. Closing is not the same as cancelling a server-side preview; it can no longer be confirmed from the closed panel.

When the approved Azure binding is active, the operator can opt in **for one typed message**. The unchecked control is enabled only after text has been entered; editing the text or sending a turn clears consent. The server sends just the trimmed message, a fixed classification instruction, and a closed `{topic, language}` schema to the shared [Azure Responses adapter](azure-gpt41.md). Do not type credentials or bill details into a message you opt to send. No conversation history, selected record, filename, invoice values, source page, upload, or credentials are appended to the model input. The model has no tools. All displayed facts and action parameters come from local code, not a model-generated answer. The adapter uses `store:false`; this is not a guarantee about Azure operational retention.

## Reviewed writes

1. Open the relevant document and choose **This document**. Select **Draft correction** for a completed invoice, or **Draft retry** for a failed document.
2. For a correction, choose a specific invoice and field. Enter the value from the source or explicitly select **Clear this field instead**. Supply a reason for either kind of change.
3. **Prepare proposal** pins the target, current and proposed values, expected invoice revision or document attempt, reason and expiry. It does not change an invoice or queue a job. A new proposal replaces any prior preview in the same browser session, including one in another tab.
4. Check the displayed source, values and reason. **Discard proposal** invalidates it. To apply it, check **I reviewed the target, values and reason** and click **Confirm change**. Typing “yes” into chat cannot confirm anything.

A proposal expires after five minutes. Its random handle is returned only in the response body; the database stores its SHA-256 digest bound to the current session and authenticated user. Logout removes pending previews with the session. The handler rechecks the current session and expected state, consumes the handle and applies the change in one transaction. Parallel confirmations cannot apply it twice. Corrections use the existing version check, validation, before/after revision and authenticated actor; original fields and evidence remain unchanged. A retry records the reviewer and reason in processing history and queues the source, **not** a successful processing result. No action can pay a bill, email a third party, create credentials or run arbitrary commands.

If a confirmation times out, **inspect the record and its history**. A missing receipt does not mean the write failed. The widget never replays a write. For stale, replaced or expired proposals, read the latest target and prepare a fresh proposal.

## HTTP contract

The router is `ledgerlens.assistant.assistant_router(engine, cfg, auth)`; include it directly on the app before `db.initialize()`. Its prefix is already `/api/v1/assistant`. `assistant_proposals` is an additive table registered on the existing metadata. The named `WorkspaceAssistant` export imports its own stylesheet and belongs only in the protected shell.

Every route requires a live browser session. All POSTs additionally require the existing exact-Origin and `X-CSRF-Token` checks (`sendJSON` in the widget). Explicit Basic clients and integration keys, including ones with all normal automation scopes, cannot use the assistant. This is one shared team workspace, not per-user document ownership. Cross-session proposal use is denied even for the same username.

| Method and route under `/api/v1/assistant` | Request / effect |
| --- | --- |
| `GET /status` | Local configuration metadata only; no inference or key-content read. |
| `POST /chat` | Typed example: `{"message":"¿Qué documentos requieren revisión?","language":"es","use_azure":false}`. Shortcut example: `{"topic":"queue","language":"bn"}`. `document_id` is an optional canonical UUID for explicitly selected local context. Returns `reply`, `language`, `topic`, `mode`, `model_status`, `actual_model`, `inference_verified`, optional summary/document and local source IDs. No write proposal is created by chat. |
| `POST /proposals` | `correct_field`: `document_id`, `invoice_id`, `version`, `field`, `value` (visible text, or explicit `null` to clear), `reason`. `retry_document`: `document_id`, `attempts`, `reason`. Both take `action` and an optional supported `language`. Returns the immutable preview and `proposal_id`. |
| `POST /proposals/confirm` | Only `{"proposal_id":"<handle>","confirmed":true}`. No replacement target, value, reason or actor accepted. Returns a receipt, including the new version on correction. |
| `POST /proposals/cancel` | Only `{"proposal_id":"<handle>"}`. Success is `204` with no body. |

Requests are JSON objects; unknown fields and duplicate keys are rejected. Limit: 16 KiB per body, 1,200 characters per message, 256 per correction value, 3–240 per reason. Each API process allows 60 workflow requests/minute per user, at most eight model requests/minute per user, and four concurrent model requests total. `401`/`403` indicate a session, origin or authorization problem; `404` an unknown target; `409` an unusable proposal or changed target; `413`/`415`/`422` invalid input; `429` means wait. Assistant responses are private and not cacheable.

### Configuration is not inference proof

`GET /api/v1/assistant/status` is the integration/UI QA endpoint. `azure_configured` means the API process passed the adapter’s opt-in, fixed provider/endpoint/model/strategy and key-path checks. `azure_active` additionally means the file metadata is suitable for attempting a call; it does **not** authenticate the key or reach Azure. `configured_model` is the requested binding, not a returned model ID. Status always reports `inference_verified:false`.

Only a successfully completed, schema-checked interpretation of an opted-in typed message reports `mode:"azure"`, `model_status:"verified"`, `inference_verified:true`, and the **actual** reported GPT-4.1 model identifier. Otherwise the reply is explicitly local, with `actual_model:null` and `inference_verified:false`. An HTTP 200, a configured deployment, a local answer, or a mocked test is not evidence of deployed inference. No model activation, live probe, or key provisioning is part of installing the widget.

## Offline verification

From the repository root:

```sh
.venv/bin/python -m pytest -q tests/test_assistant*.py
cd frontend
npm run test:ui -- tests/assistant.spec.ts tests/assistant-actions.spec.ts
```

The API tests use disposable sessions and synthetic data. The browser tests use an isolated API/worker, desktop and mobile Chromium, and the normal sign-in/CSRF flow. The consent scenario simulates configuration metadata while leaving inference disabled. No external model call or real workspace data is needed.
