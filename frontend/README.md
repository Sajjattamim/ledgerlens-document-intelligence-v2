# LedgerLens public site and operator workspace

`/` explains the review workflow using three figures transcribed from a publicly released Dover District Council invoice, with a link to its source page. They are not live workspace records or an assertion of payment. Neither the homepage nor `/login` reads workspace data. The private document queue at `/dashboard` and the other operator pages use the `/api/v1` service. Originals, source quotes and corrections are separate. Fonts and icons are bundled locally.

## Run

Start the repository's API, worker and reviewer account as described in the [root README](../README.md). From `frontend/`, with Node 24 LTS:

```sh
npm ci
export LEDGERLENS_ORIGIN=http://127.0.0.1:3200
INTERNAL_API_ORIGIN=http://127.0.0.1:8200 npm run dev -- --hostname 127.0.0.1 --port 3200
```

Open `http://127.0.0.1:3200` and choose **Sign in**. Use an existing reviewer account; the site does not create accounts or reset passwords. The API issues a Secure, HttpOnly session cookie. Use HTTPS outside loopback. Expired sessions return to `/login`; accepted return paths stay inside the workspace and preserve the query. **Sign out** revokes the session and returns to `/`.

The browser uses same-origin API requests. Login is a JSON POST with `X-LedgerLens-Request: browser`. Subsequent writes, including uploads and logout, send the session’s `X-CSRF-Token`. It lives only in memory and is fetched again after a reload. Passwords, session cookies and CSRF values do not belong in browser storage, URLs, public environment variables or logs. Explicit Basic API clients remain supported; the browser flow has no native password prompt.

Caddy can route `/api` directly. When using Next alone, set `LEDGERLENS_ORIGIN` to the public UI origin in **both the API and Next server environments**. The proxy checks and preserves that browser origin on writes; `INTERNAL_API_ORIGIN` is the private destination, not the browser origin. If neither process has a configured public origin, the Next rewrite retains its host-based same-origin check and translates the verified origin for the upstream host check. The rewrite and private-page session verifier use the same fixed `INTERNAL_API_ORIGIN` (set **when building**). Authenticated HTML and session checks are not cached.

```sh
INTERNAL_API_ORIGIN=http://127.0.0.1:8200 npm run build
HOSTNAME=127.0.0.1 PORT=3200 npm start
```

The build produces `.next/standalone/server.js` and copies the bundled static assets into the standalone output. The dependency lock is `package-lock.json`.

## Operator workflows

- **Document queue:** Upload or drop multiple files. Receipts distinguish new records from identical content already on file. Counts, stage, saved pages/blocks and review flags come from the API; empty, unavailable and zero are distinct. Active jobs refresh automatically while the tab is visible.
- **Review:** Open a record from the queue. Inspect its pages/sheet blocks, switch between a safe PNG preview and text where supported, and select a field or line-item citation. The exact quote, page and any reported sheet/cell accompany that selection. Edit with a reason; a stale revision is rejected and the unsaved draft is retained until you choose to reload. Original readings and the API's before/after audit remain available. Failed jobs have a retry action. Completed documents offer a separate resubmission action for another extraction pass; use a reasoned invoice correction for a single value.
- **Mobile bills:** A recognized AT&T invoice can expose an optional external provider link. Only the exact provider and portal URL returned in `invoice.payment_portal` are accepted. Source text is never converted to payment links. Leaving LedgerLens does not submit or verify payment, and there is no editable payment status.
- **Search:** Choose keyword, semantic or hybrid. The page shows the actual engine (including fallback), source snippet and page link, or the API's unavailable response.
- **Reconciliation:** Choose a document and invoice on each side; results show the API's values, statuses and decimal deltas. Saved comparisons show the revision numbers used and link back to the stored comparison. Missing values are not replaced by zero.
- **Evaluation:** `/evaluation` shows the published extraction benchmark, or says when none is available. Designated administrators with a browser session can follow **Training data** to `/evaluation/training`. It shows the published synthetic dataset's split counts, archive size and SHA-256, and links to the API-protected ZIP. Its offline rule scores are not model or document-extraction results. No training or provider call is started. The link and package details are withheld unless the API verifies the session, role and release.

## Verification

```sh
npm run lint
npm run typecheck
npm run test:unit
npm run build
npx playwright install chromium  # add --with-deps on a fresh Linux runner
npm run test:ui
```

The browser suite starts its own real FastAPI process, worker, browser and Next server. It creates an isolated SQLite store, one-run administrator and reader accounts, and a synthetic release generated offline with `training.package` under ignored `.runtime/`, then removes them. Public and sign-in tests import from `@playwright/test` and start anonymous. Operator tests import `{ test, expect }` from `./workspace` to use API-issued cookie sessions in memory, not a saved storage-state file. It never uses an existing backend or operator password. The repo's `../.venv/bin/python` must have the backend requirements installed; use `LEDGERLENS_TEST_PYTHON` for a different interpreter. Keep the project's `evaluation/fixtures` inputs available. Tests use actual multipart uploads and persisted API responses, not intercepted API results. Only failed-test screenshots are captured by default; credential-bearing request traces are disabled.

Default test ports are 3321 (UI) and 18271 (API). For a production browser run, build for the **isolated** API port; this is not the normal deployment build:

```sh
INTERNAL_API_ORIGIN=http://127.0.0.1:18271 npm run build
UI_TEST_PRODUCTION=1 npm run test:ui
```

`UI_TEST_REPORT=/absolute/path/to/report.json` tests an actual published benchmark; without it the suite exercises the unpublished state. Set `LEDGERLENS_MODEL_DIR` to provisioned local model assets to exercise vector inference. No model is downloaded by the application. Set `UI_TEST_EXPECT_SEMANTIC=1` to require real vector results, or `LEDGERLENS_DISABLE_SEMANTIC=1` to verify the explicit unavailable/fallback paths. Set `UI_TEST_SCREENSHOTS=1` to retain success screenshots from the isolated test workspace.
