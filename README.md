# LedgerLens: document intelligence for finance teams

Upload financial documents, trace extracted values to their original pages or cells, correct them with an audit trail, and compare invoices against other invoices or spreadsheet registers. This public distribution starts with a new Git history. It contains application source, synthetic test fixtures and reproducible validation tools, not an existing team's records or access details.

## Run a fresh installation

Requirements: Linux, Docker Engine and Compose v2.24.4 or later. From the repository root:

```sh
python3 scripts/bootstrap.py
docker compose build api web
docker compose up -d db
docker compose run --rm api python -m ledgerlens.accounts reviewer
export LEDGERLENS_INTEGRATION_ADMINS=reviewer
docker compose up -d --wait db api worker web gateway
```

Open `http://127.0.0.1:8080/login` on the host. Account creation prompts privately; the password must be 14–256 characters. The optional administrator setting allows this existing account to manage integration keys and access the training download. Leave it unset for ordinary reviewers. Use HTTPS for any non-loopback deployment. Configure your own host and preserve the same browser origin through your reverse proxy. The default publishes only the gateway on loopback; the API, database and worker have no public listener. This bootstrap is for a new workspace, not a procedure for replacing a populated database. See [Compose upgrades](docs/compose-upgrade.md).

## Review a bill

1. Upload the [synthetic PDF](evaluation/fixtures/demo/service-invoice.pdf) and [matching Excel register](evaluation/fixtures/demo/service-register.xlsx) from the dashboard. The API persists the originals before it accepts the job. The worker records actual processing stages and counts.
2. Open an invoice, inspect its printed evidence and validation findings, and make a reasoned correction if appropriate. Earlier values remain in the audit trail. Use reconciliation to compare revisions; the supplied synthetic pair differs by USD 5.00.
3. Search saved fields and page text. Semantic retrieval requires [locally provisioned model assets](docs/search.md); unavailability is reported rather than replaced with invented scores. The optional [workspace assistant](docs/workspace-assistant.md) can summarize the queue or interpret an opted-in request using an operator-approved model. Neither the assistant nor the carrier-portal link pays a bill.
4. Open `/evaluation` for measured results. Designated administrators can open `/evaluation/training` and download the validated synthetic package (66 training, 30 validation, 30 blind test examples). It is not a trained model. Authentication, private response caching and file integrity are checked on the API. No recording of a private workspace is included. The protected walkthrough endpoint returns 404 unless the operator supplies a recording they have permission to share.

## Develop and verify

Use Python 3.12, Node 24, Tesseract OCR with English data, and DejaVu fonts. Build and test using the lockfiles rather than globally installed project libraries:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r backend/requirements-dev.txt
.venv/bin/python -m pytest
cd frontend
npm ci
npm run lint
npm run typecheck
npm run test:unit
INTERNAL_API_ORIGIN=http://127.0.0.1:18271 npm run build
npx playwright install chromium
UI_TEST_PRODUCTION=1 npm run test:ui
```

The browser suite uses a disposable local database and real session authentication. See [frontend development](frontend/README.md) and [evaluation](evaluation/README.md) for independent test inputs, repro commands and interpretation. For a native local instance, set `PYTHONPATH=$PWD/backend`, `LEDGERLENS_DATA=$PWD/var`, `LEDGERLENS_USERS=$PWD/var/users.json` and `LEDGERLENS_ORIGIN=http://127.0.0.1:3200` in the API and worker shells, create an account with `.venv/bin/python -m ledgerlens.accounts reviewer`, run `make backend` and `make worker` in separate shells, then run the [Next development server](frontend/README.md#run). Generate the optional native training artifact in a new directory with `.venv/bin/python -m training.package --out reports/training`. Docker builds it offline in a separate build stage.

[Architecture and schema](docs/architecture.md) · [OpenAPI contract](docs/openapi.json) · [Extraction](docs/extraction.md) · [Optional Azure integration](docs/azure-gpt41.md) · [Security](SECURITY.md) · [AI assistance disclosure](AI_USAGE.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)
