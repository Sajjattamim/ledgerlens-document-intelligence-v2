"""Only the verified offline role-selection run may be published to workspace administrators."""

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "ledgerlens-training-v1.zip"
RUN_HASHES = {
    "data/train.jsonl": "247ee9bb391495297675fcd54729b0c9f06c1d6ee68329a53ac941a079c1f7be",
    "data/validation.jsonl": "bd6d10513b364e6f5f9b6356dbf28e97d1d6b35fe934f13ee930d38baade324d",
    "data/test-inputs.jsonl": "9bc28e6a2b158f82581db015f1f1b491177dbf7efc4a317d9b8629cf1c685938",
    "data/manifest.json": "a8791e2deadd02e611d218b30b03450f225af23f597be2b6546c0df9a1c87711",
    "abstain.json": "3b50d6d1f02cea29db43c8398f9848849feb2e271b93deb44041f2ac1d86174f",
    "english-roles.json": "061ef2abacf48177c1f262be66c94b352ae86646e1e4847b0198dac08453b64d",
    "select-all.json": "9d55b7c6e8bd3c7025945c1598837e1982d4f66afc26be11f87f05a5235e11f9",
    "abstain-predictions.jsonl": "a320135eadc491d0ebe1bac33b4a7885d04f874a63adcd6004b9d7dc0dabaebe",
    "abstain-replay.json": "03c79318ca9569e1546270e07960b09752fb290f968c825cd596000985fe34c4",
}


def test_offline_package_contains_the_complete_verified_run(tmp_path):
    def build(name):
        directory = tmp_path / name
        result = subprocess.run(
            [sys.executable, "-B", "-m", "training.package", "--out", str(directory)],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
        return directory

    out = build("first")
    assert {p.name for p in out.iterdir()} == {"catalog.json", ARCHIVE}
    catalog = json.loads((out / "catalog.json").read_bytes())
    data = (out / ARCHIVE).read_bytes()
    assert catalog == {
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "splits": {"train": 66, "validation": 30, "test": 30},
    }
    assert (build("second") / ARCHIVE).read_bytes() == data
    with zipfile.ZipFile(out / ARCHIVE) as z:
        assert z.testzip() is None
        assert set(z.namelist()) == set(RUN_HASHES) | {
            "role_families_v1.json",
            "azure-field-roles-v1.txt",
            "README.md",
        }
        assert len(z.namelist()) == len(set(z.namelist()))
        for name, sha in RUN_HASHES.items():
            assert hashlib.sha256(z.read(name)).hexdigest() == sha, name
        assert (
            z.read("role_families_v1.json") == (ROOT / "training/fixtures/role_families_v1.json").read_bytes()
        )
        assert z.read("azure-field-roles-v1.txt") == (ROOT / "prompts/azure-field-roles-v1.txt").read_bytes()
        assert "not a fine-tuned model" in z.read("README.md").decode().lower()

    # A later invocation must not replace files in an existing destination.
    result = subprocess.run(
        [sys.executable, "-B", "-m", "training.package", "--out", str(out)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode != 0 and (out / ARCHIVE).read_bytes() == data
