"""The development permission check must exercise the checkout without changing source."""

import json
import subprocess
import sys
from pathlib import Path

CHECK = Path(__file__).resolve().parents[1] / "scripts/check_worker_access.py"


def fake_checkout(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / "scripts").mkdir()
    (path / "backend/ledgerlens").mkdir(parents=True)
    (path / "frontend").mkdir()
    existing = path / "backend/ledgerlens/feature.py"
    existing.write_text("result = 1\n")
    program = path / "scripts/check_worker_access.py"
    assert CHECK.is_file(), "The per-worker development permission check is missing."
    program.write_bytes(CHECK.read_bytes())
    return existing, program


def test_rw_check_leaves_source_and_directory_entries_unchanged(tmp_path):
    root = tmp_path / "checkout"
    source, program = fake_checkout(root)
    before = source.stat()
    entries = set(source.parent.iterdir())
    done = subprocess.run(
        [sys.executable, str(program), "backend/ledgerlens/feature.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(done.stdout)
    assert report["ok"] and report["files"] == 1 and report["directories"] >= 1
    assert source.read_text() == "result = 1\n" and source.stat().st_mtime_ns == before.st_mtime_ns
    assert source.stat().st_mode == before.st_mode and entries == set(source.parent.iterdir())


def test_explicit_outside_symlink_or_private_file_is_never_probed(tmp_path):
    root = tmp_path / "checkout"
    _, program = fake_checkout(root)
    external = tmp_path / "outside.txt"
    external.write_text("fixture, not a credential")
    (root / "backend/link.py").symlink_to(external)
    (root / "backend/.env").write_text("fixture, not a credential")
    for target in ("../outside.txt", "backend/link.py", "backend/.env", ".git/config", str(external)):
        run = subprocess.run(
            [sys.executable, str(program), target], cwd=tmp_path, capture_output=True, text=True, check=False
        )
        assert run.returncode != 0 and "fixture, not a credential" not in (run.stdout + run.stderr)
    assert external.read_text() == "fixture, not a credential"
