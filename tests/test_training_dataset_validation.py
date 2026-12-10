"""Fail closed before exporting any part of an invalid source fixture."""

import hashlib
import json
from copy import deepcopy

import pytest
from test_training_dataset import cli, training_path  # noqa: F401 - module-scoped import path


def changed(name):
    from training import dataset

    obj = json.loads(dataset.FIXTURE.read_bytes())
    family = obj["families"][0]
    case = family["cases"][0]
    if name == "source":
        obj["provenance"] = "external"
    elif name == "version":
        obj["version"] = True
    elif name == "free text":
        family["quote"] = "should never be exported"
    elif name == "private label":
        family["labels"][0] = "should never be exported"
    elif name == "private field":
        case["fields"][0] = "should never be exported"
    elif name == "family ID":
        family["id"] = "should never be exported"
    elif name == "split":
        family["split"] = "external"
    elif name == "missing field":
        case["fields"].pop()
    elif name == "duplicate field":
        case["fields"][1] = case["fields"][0]
    elif name == "out-of-range target":
        case["selected"] = [0]
    elif name == "duplicate target":
        case["selected"] = [1, 1]
    elif name == "boolean target":
        case["selected"][0] = True
    elif name == "wrong annotation":
        case["selected"] = [1, 2]
    elif name == "duplicate input":
        family["cases"].append(deepcopy(case))
    elif name in {"renamed sibling", "alias sibling"}:
        copy = deepcopy(family)
        copy.update(id="syn-99", split="test")
        copy["labels"].reverse()
        if name == "alias sibling":
            copy["labels"] = [{"issued by": "seller", "purchaser": "buyer"}.get(v, v) for v in copy["labels"]]
        for row in copy["cases"]:
            row["fields"].reverse()
            row["selected"] = [len(row["fields"]) + 1 - i for i in row["selected"]]
        obj["families"].append(copy)
    elif name == "duplicate family ID":
        obj["families"][1]["id"] = family["id"]
    elif name == "too few training rows":
        obj["families"] = [f for f in obj["families"] if f["split"] != "train" or f["id"] == "syn-05"]
    else:
        raise AssertionError(name)
    return obj


@pytest.mark.parametrize(
    "name",
    [
        "source",
        "version",
        "free text",
        "private label",
        "private field",
        "family ID",
        "split",
        "missing field",
        "duplicate field",
        "out-of-range target",
        "duplicate target",
        "boolean target",
        "wrong annotation",
        "duplicate input",
        "renamed sibling",
        "alias sibling",
        "duplicate family ID",
        "too few training rows",
    ],
)
def test_rejects_invalid_or_leaking_fixtures_before_writing(tmp_path, monkeypatch, name):
    from training import dataset

    source = tmp_path / "fixture.json"
    source.write_text(json.dumps(changed(name)), encoding="utf-8")
    monkeypatch.setattr(dataset, "FIXTURE", source)  # No fixture-source switch on the CLI.
    out = tmp_path / "out"
    with pytest.raises(ValueError) as exc:
        dataset.prepare(out)
    assert "should never be exported" not in str(exc.value)
    assert not out.exists()


def test_validate_reconstructs_the_bundle_not_just_its_untrusted_manifest(tmp_path):
    out = tmp_path / "data"
    built = cli("prepare", "--out", out)
    assert built.returncode == 0, built.stderr
    checked = cli("validate", "--dataset", out)
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout) == json.loads(built.stdout)
    # Alter BOTH the data and the matching hash in the manifest.
    path = out / "train.jsonl"
    path.write_bytes(path.read_bytes().replace(b"supplier_name", b"customer_name", 1))
    manifest = json.loads((out / "manifest.json").read_bytes())
    manifest["sha256"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    checked = cli("validate", "--dataset", out)
    assert checked.returncode != 0 and "train.jsonl" in checked.stderr
    assert not checked.stdout


def test_prepare_does_not_overwrite_existing_content_or_read_arbitrary_fixture_paths(tmp_path):
    sentinel = tmp_path / "existing"
    sentinel.write_bytes(b"unchanged")
    collision = cli("prepare", "--out", tmp_path)
    assert collision.returncode != 0 and "empty" in collision.stderr
    external = cli("prepare", "--out", tmp_path / "new", "--fixtures", sentinel)
    assert external.returncode != 0 and "unrecognized arguments" in external.stderr
    assert list(tmp_path.iterdir()) == [sentinel] and sentinel.read_bytes() == b"unchanged"
