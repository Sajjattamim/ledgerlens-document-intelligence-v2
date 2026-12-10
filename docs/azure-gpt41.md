# Optional hosted inference

Hosted requests are disabled by default. To use the optional Azure GPT-4.1 Responses adapter, an operator must authorize exactly one Azure resource and deployment. The adapter checks an independently configured literal endpoint pin *before* accessing its service-specific credential. A document, browser or request cannot supply this configuration. No production resource hostname or credential is distributed.

Example service environment (substitute your own verified resource for `your-resource` in **both** URLs):

```text
LEDGERLENS_LLM_ENABLED=1
LEDGERLENS_LLM_PROVIDER=azure-responses
LEDGERLENS_LLM_MODEL=gpt-4.1
LEDGERLENS_LLM_STRATEGY=evidence_ids
LEDGERLENS_AZURE_ALLOWED_ENDPOINT=https://your-resource.services.ai.azure.com/openai/v1/responses
LEDGERLENS_LLM_BASE_URL=https://your-resource.services.ai.azure.com/openai/v1/responses
LEDGERLENS_AZURE_KEY_FILE=/srv/ledgerlens/private/provider-key
```

Provision the credential through the operator's secret channel, not in this repository or as a browser configuration value. The credential must be a regular mode-0600 file directly inside the operator-controlled `/srv/ledgerlens/private` directory, readable only by the service user. The adapter rejects redirects, environment proxies, paths outside that directory, non-HTTPS URLs, unapproved hosts and other request paths. The standard deployment is offline: configuring network egress and a read-only credential mount on the intended API/worker services is a separate operator action.

The worker sends candidate IDs, known field roles, printed-label categories and layout hints—not invoice values or original images. It accepts only selections grounded locally to literal evidence. The assistant sends the single typed message only on reviewer opt-in; the model selects a topic and language, and the application obtains actual counts and records from the database. On a failure the UI must not label local processing as verified hosted inference.

For an authorized live check, run `PYTHONPATH=backend .venv/bin/python scripts/probe_azure_gpt41.py` in the configured service environment. This uses a fictional invoice and verifies the model-reported identifier, selected supplier, page, quote and retained null tax. It does not start a training job or use customer documents. For the training dataset and offline baselines see [fine-tuning preparation](fine-tuning.md).
