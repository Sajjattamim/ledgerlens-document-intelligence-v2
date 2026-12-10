"""Offline scoring of request-local ID sets on the held-out split."""

from pathlib import Path

from .dataset import LANGUAGES, ROLES, Bundle, digest, strict_json

BASELINES = ("select-all", "abstain", "english-roles")


def baseline_ids(name, cards):
    """Only model-visible input here, never the expected selection, split or language."""
    if name == "select-all":
        return {c["id"] for c in cards}
    if name == "abstain":
        return set()
    if name == "english-roles":
        return {c["id"] for c in cards if c["label"] in ROLES and c["field"] == ROLES[c["label"]][0]}
    raise ValueError("unknown baseline")


def ratio(n, d):
    return n / d if d else None


def metrics(examples, predictions):
    exact = tp = fp = supported = unsupported = 0
    missing = invalid = abstention_cases = correct_abstentions = 0
    for ident, ex in examples.items():
        gold = set(ex.selected)
        supported += len(gold)
        unsupported += len(ex.cards) - len(gold)
        abstention_cases += not gold
        if ident not in predictions:
            missing += 1
            continue
        selected = predictions[ident]
        if selected is None:
            invalid += 1
            continue  # Malformed outputs get neither partial credit nor credit for abstention.
        exact += selected == gold
        correct_abstentions += not gold and not selected
        tp += len(gold & selected)
        fp += len(selected - gold)
    n, fn = len(examples), supported - tp
    return {
        "examples": n,
        "valid": n - missing - invalid,
        "missing": missing,
        "invalid": invalid,
        "exact": exact,
        "exact_match": ratio(exact, n),
        "supported": supported,
        "unsupported": unsupported,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, supported),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "false_selection_rate": ratio(fp, unsupported),
        "abstention_cases": abstention_cases,
        "correct_abstentions": correct_abstentions,
        "abstention_accuracy": ratio(correct_abstentions, abstention_cases),
    }


def score(bundle, predictions, predictor):
    return {
        "task": bundle.manifest["task"],
        "source": "synthetic",
        "split": "test",
        "predictor": predictor,
        "test_inputs_sha256": bundle.manifest["sha256"]["test-inputs.jsonl"],
        "manifest_sha256": digest(bundle.files["manifest.json"]),
        "overall": metrics(bundle.test, predictions),
        "by_language": {
            lang: metrics({k: ex for k, ex in bundle.test.items() if ex.language == lang}, predictions)
            for lang in LANGUAGES
        },
    }


def evaluate_baseline(bundle: Bundle, name: str) -> dict:
    predictions = {k: baseline_ids(name, ex.cards) for k, ex in bundle.test.items()}
    return score(bundle, predictions, f"baseline:{name}")


def selected_ids(content: str, cards) -> set[str] | None:
    """Reject the whole answer on any schema, ID or uniqueness error, just like inference."""
    try:
        obj = strict_json(content)
    except ValueError:
        return None
    if not isinstance(obj, dict) or obj.keys() != {"selected"} or not isinstance(obj["selected"], list):
        return None
    selected = obj["selected"]
    allowed = {c["id"] for c in cards}
    if (
        len(selected) > len(allowed)
        or any(not isinstance(i, str) or i not in allowed for i in selected)
        or len(set(selected)) != len(selected)
    ):
        return None
    return set(selected)


def evaluate_predictions(bundle: Bundle, path: Path) -> dict:
    # The scorer reads only an explicit local JSONL, never an endpoint, provider log or evidence file.
    limit = 8 * 1024 * len(bundle.test)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("expected a size-bounded, regular local predictions file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("oversized prediction file")
    predictions = {}
    # Split only on physical LF. A U+2028 in raw assistant text is not another JSONL row.
    lines = raw.decode("utf-8-sig").split("\n")
    if lines[-1] == "":
        lines.pop()
    for n, line in enumerate(lines, 1):
        try:
            row = strict_json(line)
        except ValueError:
            raise ValueError(f"prediction line {n}: invalid JSONL") from None
        if (
            not isinstance(row, dict)
            or row.keys() != {"id", "content"}
            or not isinstance(row["id"], str)
            or not isinstance(row["content"], str)
        ):
            raise ValueError(f"prediction line {n}: expected string id and content only")
        ident = row["id"]
        if ident not in bundle.test or ident in predictions:
            raise ValueError(f"prediction line {n}: unknown or duplicate held-out ID")
        predictions[ident] = selected_ids(row["content"], bundle.test[ident].cards)
    return {**score(bundle, predictions, "local-predictions"), "predictions_sha256": digest(raw)}
