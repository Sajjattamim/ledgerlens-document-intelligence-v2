"""The SFT inputs are the hosted selector's role cards, never invoice evidence."""

import codecs
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", autouse=True)
def training_path():
    # pytest's console entry point adds backend/, not the repository-root training package.
    with pytest.MonkeyPatch.context() as context:
        context.syspath_prepend(str(ROOT))
        yield


def cli(*args):
    # -S: the three offline commands must work without site packages/SDKs.
    return subprocess.run(
        [sys.executable, "-B", "-S", "-m", "training", *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]


def test_prepare_exports_supervised_conversations_in_the_hosted_contract(tmp_path):
    from ledgerlens.provider import _EXTRA_ROLES
    from ledgerlens.selection import Candidate, hosted_request

    from training.dataset import ROLES

    assert all(_EXTRA_ROLES.get(en) == spec[0] for en, spec in ROLES.items())

    run = cli("prepare", "--out", tmp_path)
    assert run.returncode == 0, run.stderr
    for split in ("train", "validation"):
        path = tmp_path / f"{split}.jsonl"
        assert path.read_bytes().startswith(codecs.BOM_UTF8)
        rows = records(path)
        assert len(rows) >= 10
        answers = set()
        for row in rows:
            assert row.keys() == {"messages"}
            system, user, assistant = row["messages"]
            assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
            assert all(m.keys() == {"role", "content"} for m in row["messages"])
            payload = json.loads(user["content"])
            assert payload.keys() == {"candidates"}
            cards = payload["candidates"]
            options = {}
            for n, card in enumerate(cards, 1):
                assert card.keys() == {"id", "field", "label", "layout"}
                assert card["id"] == f"c{n}"
                assert card["layout"] in {"same_line", "next_line"}
                quote = "label: hidden" if card["layout"] == "same_line" else "label:\nhidden"
                options[card["id"]] = Candidate({"field": card["field"], "quote": quote}, card["label"])
            hosted = hosted_request(options)  # Project only. No provider or HTTP call.
            assert system["content"] == hosted["instructions"]
            assert json.loads(hosted["input_text"]) == payload
            target = json.loads(assistant["content"])
            assert target.keys() == {"selected"}
            selected = target["selected"]
            assert isinstance(selected, list) and len(set(selected)) == len(selected)
            assert set(selected) <= options.keys()
            answers.add("abstain" if not selected else "all" if len(selected) == len(cards) else "mixed")
        assert answers == {"all", "mixed", "abstain"}


def test_bundle_is_reproducible_and_test_prompts_have_no_answer_or_group_metadata(tmp_path):
    from training.dataset import ROLES

    out = tmp_path / "a"
    other = tmp_path / "b"
    for folder in (out, other):
        run = cli("prepare", "--out", folder)
        assert run.returncode == 0, run.stderr
    assert (out / "manifest.json").is_file()
    report = json.loads((out / "manifest.json").read_bytes())
    assert report["source"] == "synthetic" and report["model"] == "gpt-4.1-2025-04-14"
    assert (
        report["fixture_sha256"]
        == hashlib.sha256((ROOT / "training/fixtures/role_families_v1.json").read_bytes()).hexdigest()
    )
    assert (
        report["prompt_sha256"]
        == hashlib.sha256((ROOT / "prompts/azure-field-roles-v1.txt").read_bytes()).hexdigest()
    )
    files = {"train.jsonl", "validation.jsonl", "test-inputs.jsonl"}
    assert report["sha256"].keys() == files
    assert {p.name for p in out.iterdir()} == files | {"manifest.json"}
    for path in out.iterdir():
        assert path.read_bytes() == (other / path.name).read_bytes()
        if path.name in files:
            assert hashlib.sha256(path.read_bytes()).hexdigest() == report["sha256"][path.name]

    concepts = {word: (en, role) for en, (role, es, fr) in ROLES.items() for word in (en, es, fr)}
    families_seen, templates_seen, inputs_seen = set(), set(), set()
    for split, filename in (
        ("train", "train.jsonl"),
        ("validation", "validation.jsonl"),
        ("test", "test-inputs.jsonl"),
    ):
        rows = records(out / filename)
        stats = report["splits"][split]
        assert stats["examples"] == len(rows)
        assert set(stats["languages"]) == {"en", "es", "fr"} and sum(stats["languages"].values()) == len(rows)
        assert not families_seen.intersection(stats["families"])
        families_seen.update(stats["families"])
        templates, classes = set(), Counter()
        positive = negative = 0
        for row in rows:
            system, user, *answer = row["messages"]
            assert system["role"] == "system" and user["role"] == "user"
            assert user["content"] not in inputs_seen
            inputs_seen.add(user["content"])
            cards = json.loads(user["content"])["candidates"]
            templates.add(tuple(sorted(concepts[c["label"]][0] for c in cards)))
            supported = [c["id"] for c in cards if concepts[c["label"]][1] == c["field"]]
            positive += len(supported)
            negative += len(cards) - len(supported)
            classes["abstain" if not supported else "all" if len(supported) == len(cards) else "mixed"] += 1
            if split == "test":
                assert row.keys() == {"id", "messages"} and answer == []
                assert len(row["id"]) == 64 and int(row["id"], 16) >= 0
            else:
                assert json.loads(answer[0]["content"])["selected"] == supported
        assert not templates.intersection(templates_seen)  # Even after undoing translation, layout and order.
        templates_seen.update(templates)
        assert stats["classes"] == classes and all(classes[c] > 0 for c in ("abstain", "all", "mixed"))
        assert (stats["supported"], stats["unsupported"]) == (positive, negative)
    heldout = records(out / "test-inputs.jsonl")
    assert len({r["id"] for r in heldout}) == len(heldout)


def test_all_commands_stay_offline_even_with_a_configured_provider(tmp_path, monkeypatch, capsys):
    import socket

    from training.__main__ import main

    def forbidden(*args, **kwargs):
        pytest.fail("the dataset path must not resolve hosts or connect any socket")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setenv("LEDGERLENS_LLM_ENABLED", "1")
    monkeypatch.setenv("LEDGERLENS_LLM_PROVIDER", "azure-responses")
    monkeypatch.setenv("LEDGERLENS_AZURE_KEY_FILE", str(tmp_path / "must-not-open"))
    data = tmp_path / "data"
    predictions = tmp_path / "none.jsonl"
    predictions.write_bytes(b"")
    for args in (
        ["prepare", "--out", data],
        ["validate", "--dataset", data],
        ["evaluate", "--baseline", "select-all", "--dataset", data],
        ["evaluate", "--predictions", predictions, "--dataset", data],
    ):
        monkeypatch.setattr(sys, "argv", ["training", *map(str, args)])
        main()
        report = json.loads(capsys.readouterr().out)
    assert report["overall"]["missing"] == report["overall"]["examples"] > 0
