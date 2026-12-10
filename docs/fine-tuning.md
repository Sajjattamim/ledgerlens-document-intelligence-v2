# GPT-4.1 fine-tuning: prepare and evaluate offline

The task is **field-role selection**, not invoice transcription. Given an invented candidate such as `{"id":"c1","field":"customer_name","label":"issued by","layout":"same_line"}`, the correct answer is `{"selected":[]}`: the label indicates a supplier, not a customer. The only possible affirmative answer is a list of IDs from this request. No model supplies a value, performs arithmetic, edits an invoice or approves a payment.

## Run locally

From the implementation root, use Python 3.12. The three commands need only the standard library: no Azure account, SDK, keys, model weights, OCR, network or database. They do not consult worker settings, call the inference probe or submit jobs.

```sh
RUN=training/runs/gpt41-v1
python3.12 -m training prepare --out "$RUN/data"
python3.12 -m training validate --dataset "$RUN/data"
python3.12 -m training evaluate --dataset "$RUN/data" --baseline english-roles > "$RUN/baseline.json"
# With the project's existing development venv:
.venv/bin/python -m pytest -q tests/test_training_dataset*.py
```

`prepare` requires a new or empty directory. Use a new run name to rebuild. `validate` independently rebuilds the expected bytes from the bundled source and checks every file, including the manifest; matching a hash supplied by the dataset is not enough. Missing, changed, extra or symlinked bundle files are rejected. Keep reports and predictions **beside**, not inside, `data/`. `training/runs/` is git-ignored.

| Generated file | Contents and intended use |
| --- | --- |
| `train.jsonl` | 66 supervised examples; this is the only training split. |
| `validation.jsonl` | 30 supervised examples for model/checkpoint selection. |
| `test-inputs.jsonl` | 30 held-out prompts without answers. The outer `id` joins predictions locally; pass only `messages` to a predictor. Not an SFT file. |
| `manifest.json` | Task and target snapshot, split families, class/language/layout counts, supported/unsupported card counts and SHA-256 of source fixtures, prompt and each JSONL file. No invoice identifiers or example answers. |

Both SFT files use one `{"messages":[...]}` conversation per line in the supervised chat format, not the Responses inference envelope.[1] They use UTF-8 with one file-leading BOM and LF line endings (read with `utf-8-sig`). The compiler requires at least 10 training and 10 validation examples, and checks that every split includes positive, mixed and abstention targets. These checks are not service approval or a claim that the corpus is large enough to improve a model. The system turn is the [hosted selector prompt](../prompts/azure-field-roles-v1.txt) verbatim. The user turn is a JSON **string** containing only `candidates` with `id`, `field`, `label`, `layout`; the assistant turn is a JSON **string** containing only `selected`. Split, language, family, hashes and target indicators are never model inputs.

## Where the labels come from

The [fixture](../training/fixtures/role_families_v1.json) contains **42 authored cases in 12 synthetic families**. Each family fixes its split and ordered canonical labels. Each case gives the proposed fields and the **one-based positions** that should be accepted, before rendering. The [compiler and glossary](../training/dataset.py) check that the positions are distinct, in range and semantically consistent with the label/field relation. New examples must be invented directly in this format. There is no ingestion path for carrier samples, uploaded documents, production OCR, corrections, prompts from users or redacted customer records. A `synthetic` marker alone is insufficient: extra keys, unknown labels, free-form values and fields outside the glossary fail validation.

Every case is rendered in English, Spanish and French. Card order and same-line/next-line layout depend on family, label and language, not on the answer. Request-local IDs (`c1`, `c2`, …) are assigned **after** ordering. Translations, order changes and negative variants stay together; a second family with the same underlying field-role combination is rejected even under different label aliases. Identical model-visible inputs are also rejected. All three splits share the field vocabulary, but no family crosses splits.

| Split | Families | Authored cases | Rendered examples (EN / ES / FR) | Select all / mixed / abstain | Supported / unsupported cards |
| --- | ---: | ---: | --- | --- | --- |
| Train | 6 | 22 | 66 (22 / 22 / 22) | 18 / 30 / 18 | 90 / 96 |
| Validation | 3 | 10 | 30 (10 / 10 / 10) | 9 / 12 / 9 | 45 / 45 |
| Test | 3 | 10 | 30 (10 / 10 / 10) | 9 / 12 / 9 | 45 / 45 |

This is a small, known-fixture regression set, **not 126 independent invoices**. Deliberately swapped field roles and the two translated label vocabularies exercise the selector contract; they do not change which labels the live parser admits. The [runtime selector](../backend/ledgerlens/selection.py) still generates eligible candidates and binds accepted IDs to locally verified evidence. This experiment measures neither extraction accuracy on documents nor support for multilingual OCR.

## Score predictions, not the answer key

Generate predictions from `test-inputs.jsonl` without consulting the fixture labels. Keep the raw assistant text (including malformed text or a refusal). Save UTF-8 JSONL with exactly two strings per line, in any order of examples. Replace the placeholder with the **outer** ID from the matching input row:

```json
{"id":"<id from test-inputs.jsonl>","content":"{\"selected\":[\"c2\"]}"}
```

```sh
python3.12 -m training evaluate --dataset "$RUN/data" --predictions "$RUN/predictions.jsonl" > "$RUN/score.json"
```

The evaluator joins by ID, not line number. A bad outer row or duplicate/foreign example ID is a file error (nonzero exit, no score). Within a known row, a non-JSON answer, unexpected key or unknown/duplicate candidate ID invalidates the **whole** selection. Missing and invalid predictions stay in the denominators: no exact-match or abstention credit, no selected IDs applied, and all missed supported IDs count as false negatives. Poor scores are not CLI errors. Inspect `valid`, `invalid` and `missing` before interpreting rates.

- **Exact match:** identical sets of selected IDs / all test examples; list order does not matter. **Abstention accuracy:** valid empty replies / examples whose correct set is empty.
- **Micro precision, recall, F1:** count supported selections (TP), unsupported selections (FP), and missed supported cards (FN). **False-selection rate:** applied FP / all unsupported cards. An invalid response applies nothing; a low false-selection rate alone is not evidence of quality. Undefined ratios are `null`.
- Reports include overall and per-language counts, plus fingerprints of the bundle and blind inputs (also the prediction file when supplied). Compare the *same* test fingerprint. Keep test gold away from the predictor, and use validation, not repeated test runs, to choose prompts or checkpoints.

The included no-model baselines read only the cards. On the shipped test split:

| Baseline | Exact | TP / FP / FN | Correct abstentions |
| --- | ---: | --- | ---: |
| `abstain` | 9/30 | 0 / 0 / 45 | 9/9 |
| `select-all` | 9/30 | 45 / 45 / 0 | 0/9 |
| `english-roles` (English glossary only) | 16/30 | 15 / 0 / 30 | 9/9 |

These numbers are not GPT-4.1 results. For this closed glossary an explicit label-to-field rule can solve the classification task; compare that inexpensive option before pursuing model training. A perfect score on these fixtures would not establish an advantage on unseen bills.

## Separate approval for any future Azure experiment

**Stop after local evaluation under this workflow.** No data has to leave the checkout. A future cloud experiment would be a separate operator decision, not another flag to this CLI.

1. **Data and budget approval:** obtain approval for the exact synthetic train and validation fingerprints, destination, access, retention/deletion plan and spending limit. Keep the test prompts and gold local. Never substitute public carrier documents, customer bills or reviewer corrections.
2. **Confirm current support:** target `gpt-4.1`, version `2025-04-14`, supervised text fine-tuning. Confirm model/version, SFT access, training type, residency, supported training **and** deployment regions, permissions and quota for the intended resource.[1][2][4] An existing `gpt-4.1` inference deployment at `/openai/v1/responses` is not a fine-tuned model and does not prove training availability.
3. **Estimate the whole experiment:** budget training tokens × epochs × current SFT rate, plus baseline/candidate evaluation inference, serving charges and applicable hosting charges until cleanup. Global training is not a regional residency guarantee.[3] The local tool reports example counts, not a tokenizer-based cost estimate.
4. **Only if separately approved:** follow Microsoft's SFT procedure for the approved train and validation files; record the job ID, base version, file hashes, hyperparameters and selected checkpoint.[1] A completed job still needs a **separate named deployment** to serve the tuned model.[4] Do not replace, rename or silently repoint the existing worker's base deployment.
5. **Compare and decide:** under any separately approved inference evaluation, give base and candidate identical blind inputs, score saved responses offline, and review per-language exact match, false selections, abstentions, malformed outputs, latency and cost. Retain deterministic grounding and fallback. No promotion without an explicit review; retire unused deployments and uploaded artifacts under the agreed retention policy.[1][4]

## Sources

[1] https://learn.microsoft.com/azure/ai-foundry/openai/how-to/fine-tuning — Microsoft Learn: Prepare data for supervised fine-tuning
[2] https://learn.microsoft.com/azure/ai-foundry/openai/concepts/models — Microsoft Learn: Fine-tuning models and versions
[3] https://learn.microsoft.com/azure/foundry/fine-tuning/cost-management — Microsoft Learn: Manage fine-tuning costs
[4] https://learn.microsoft.com/azure/foundry/fine-tuning/deploy-fine-tuned-models — Microsoft Learn: Deploy fine-tuned models
