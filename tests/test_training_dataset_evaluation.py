"""Scores use held-out examples, not training rows or assistant strings as a baseline."""

import json

import pytest
from test_training_dataset import cli, records, training_path  # noqa: F401 - module-scoped import path


@pytest.fixture
def bundle(tmp_path):
    out = tmp_path / "data"
    run = cli("prepare", "--out", out)
    assert run.returncode == 0, run.stderr
    return out


def test_no_model_baselines_score_held_out_cases_with_explicit_denominators(bundle):
    stats = json.loads((bundle / "manifest.json").read_bytes())["splits"]["test"]
    n, positives, negatives = (stats[k] for k in ("examples", "supported", "unsupported"))
    for baseline in ("select-all", "abstain", "english-roles"):
        result = cli("evaluate", "--dataset", bundle, "--baseline", baseline)
        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        assert report["predictor"] == f"baseline:{baseline}"
        assert report["split"] == "test" and report["source"] == "synthetic"
        assert (
            report["test_inputs_sha256"]
            == json.loads((bundle / "manifest.json").read_bytes())["sha256"]["test-inputs.jsonl"]
        )
        scores = report["overall"]
        assert scores["examples"] == scores["valid"] == n and scores["missing"] == scores["invalid"] == 0
        assert (scores["supported"], scores["unsupported"]) == (positives, negatives)
        if baseline == "select-all":
            assert (scores["tp"], scores["fp"], scores["fn"]) == (positives, negatives, 0)
            assert scores["exact"] == stats["classes"]["all"]
            assert scores["precision"] == positives / (positives + negatives) and scores["recall"] == 1
            assert scores["f1"] == 2 * positives / (2 * positives + negatives)
            assert scores["abstention_accuracy"] == 0 and scores["false_selection_rate"] == 1
        elif baseline == "abstain":
            assert (scores["tp"], scores["fp"], scores["fn"]) == (0, 0, positives)
            assert scores["exact"] == stats["classes"]["abstain"]
            assert scores["precision"] is None and scores["recall"] == scores["f1"] == 0
            assert scores["abstention_accuracy"] == 1 and scores["false_selection_rate"] == 0
        else:
            assert report["by_language"]["en"]["exact_match"] == 1
            assert all(report["by_language"][lang]["recall"] == 0 for lang in ("es", "fr"))
        assert scores["exact_match"] == scores["exact"] / n
        assert {k: v["examples"] for k, v in report["by_language"].items()} == stats["languages"]


def prediction_rows(bundle):
    # An oracle is appropriate only as a test of the scorer, never as a reported model baseline.
    from training.dataset import ROLES

    glossary = {word: field for en, (field, es, fr) in ROLES.items() for word in (en, es, fr)}
    result = []
    for row in reversed(records(bundle / "test-inputs.jsonl")):
        cards = json.loads(row["messages"][1]["content"])["candidates"]
        chosen = [c["id"] for c in reversed(cards) if glossary[c["label"]] == c["field"]]
        result.append({"id": row["id"], "content": json.dumps({"selected": chosen})})
    return result


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_raw_local_predictions_are_scored_by_id_and_set_with_coverage(bundle, tmp_path):
    rows = prediction_rows(bundle)
    path = tmp_path / "predictions.jsonl"
    write_rows(path, rows)
    result = cli("evaluate", "--dataset", bundle, "--predictions", path)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["predictor"] == "local-predictions"
    scores = report["overall"]
    assert scores["exact_match"] == scores["precision"] == scores["recall"] == scores["f1"] == 1
    assert scores["abstention_accuracy"] == 1 and scores["false_selection_rate"] == 0

    # One missing gold abstention and one invalid positive response cannot earn exact matches.
    absent = next(r for r in rows if not json.loads(r["content"])["selected"])
    positive = next(r for r in rows if json.loads(r["content"])["selected"])
    lost = len(json.loads(positive["content"])["selected"])
    positive["content"] = '{"selected":["c1","c999"]}'
    rows.remove(absent)
    write_rows(path, rows)
    result = cli("evaluate", "--dataset", bundle, "--predictions", path)
    assert result.returncode == 0, result.stderr
    worse = json.loads(result.stdout)["overall"]
    assert worse["examples"] == scores["examples"]
    assert (worse["missing"], worse["invalid"]) == (1, 1) and worse["exact"] == scores["exact"] - 2
    assert worse["tp"] == scores["tp"] - lost and worse["fn"] == lost and worse["fp"] == 0
    assert worse["correct_abstentions"] == scores["abstention_cases"] - 1


def test_fenced_duplicate_and_out_of_schema_outputs_are_not_silent_abstentions(bundle, tmp_path):
    rows = prediction_rows(bundle)
    invalid = [
        "not-json",
        '```json\n{"selected":[]}\n```',
        "{}",
        "null",
        '{"selected":false}',
        '{"selected":[1]}',
        '{"selected":["c1","c1"]}',
        '{"selected":["c999"]}',
        '{"selected":[],"extra":false}',
        '{"selected":["c999"],"selected":[]}',
        '{"selected":[NaN]}',
    ]
    for row, text in zip(rows, invalid):
        row["content"] = text
    path = tmp_path / "predictions.jsonl"
    write_rows(path, rows[: len(invalid)])
    result = cli("evaluate", "--dataset", bundle, "--predictions", path)
    assert result.returncode == 0, result.stderr
    scores = json.loads(result.stdout)["overall"]
    assert scores["valid"] == scores["exact"] == scores["correct_abstentions"] == scores["tp"] == 0
    assert (scores["invalid"], scores["missing"]) == (len(invalid), len(rows) - len(invalid))


@pytest.mark.parametrize(
    "error", ["duplicate id", "foreign id", "extra key", "duplicate key", "malformed JSON", "blank line"]
)
def test_ambiguous_or_unjoinable_prediction_files_are_setup_errors(bundle, tmp_path, error):
    first = prediction_rows(bundle)[0]
    path = tmp_path / "invalid.jsonl"
    row = json.dumps(first)
    if error == "duplicate id":
        text = row + "\n" + row
    elif error == "foreign id":
        text = json.dumps({**first, "id": "not in test"})
    elif error == "extra key":
        text = json.dumps({**first, "prompt": "should never appear in an error"})
    elif error == "duplicate key":
        text = '{"id":"ignored",' + row[1:]
    elif error == "malformed JSON":
        text = row[1:]
    else:
        text = row + "\n"
    path.write_text(text + "\n", encoding="utf-8")
    result = cli("evaluate", "--dataset", bundle, "--predictions", path)
    assert result.returncode != 0 and "prediction line" in result.stderr and not result.stdout
    assert "should never appear in an error" not in result.stderr
