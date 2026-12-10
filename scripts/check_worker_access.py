"""Linux development preflight: check source access as this worker; never grant permissions."""

import json
import os
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AREAS = {
    ".github",
    "backend",
    "deploy",
    "docs",
    "evaluation",
    "examples",
    "frontend",
    "prompts",
    "reports",
    "scripts",
    "tests",
    "training",
}
PRIVATE = {
    ".git",
    ".ssh",
    ".cache",
    ".runtime",
    ".venv",
    ".next",
    "node_modules",
    "var",
    "private",
    "secrets",
    "uploads",
    "__pycache__",
    "users.json",
    "auth.json",
    "playwright-report",
    "test-results",
}
SUFFIXES = {".key", ".pem", ".ppk", ".p12", ".pfx", ".env", ".db", ".sqlite", ".sqlite3"}
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def source_path(path):
    parts = path.parts
    if not parts or path.is_absolute() or ".." in parts:
        return False
    if (
        any(
            v in PRIVATE or v.startswith((".env", ".ll-access-", "credentials.", "id_ed25519", "id_rsa"))
            for v in parts
        )
        or path.suffix.lower() in SUFFIXES
    ):
        return False
    if path.is_relative_to("evaluation/external") or path.is_relative_to("training/runs"):
        return False
    return parts[0] in AREAS or (
        len(parts) == 1
        and (
            path.suffix in {".md", ".yaml", ".toml"}
            or path.name in {"Makefile", ".gitattributes", ".gitignore", ".dockerignore"}
        )
    )


@contextmanager
def directory(path):
    # Pin each directory so a symlink component cannot redirect a probe outside this checkout.
    with ExitStack() as close:
        fd = os.open(ROOT, DIR)
        close.callback(os.close, fd)
        for name in path.parts:
            fd = os.open(name, DIR, dir_fd=fd)
            close.callback(os.close, fd)
        yield fd


def check_file(path):
    with directory(path.parent) as parent:
        before = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("Not an ordinary, single-link source file")
        fd = os.open(path.name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            actual = os.fstat(fd)
            if (actual.st_dev, actual.st_ino) != (before.st_dev, before.st_ino):
                raise ValueError("Source file changed during the check; retry")
            # An O_RDWR handle verifies both permissions. Never read or modify real source contents;
            # the full data round trip below uses only our own scratch bytes.
        finally:
            os.close(fd)


def check_directory(path):
    with (
        directory(path) as parent,
        tempfile.TemporaryDirectory(prefix=".ll-access-", dir=f"/proc/self/fd/{parent}") as temp,
    ):
        first, second = Path(temp) / "first", Path(temp) / "second"
        first.write_bytes(b"first")
        if first.read_bytes() != b"first":
            raise OSError("Temporary file read failed")
        first.write_bytes(b"updated")
        first.rename(second)
        if second.read_bytes() != b"updated":
            raise OSError("Temporary file update failed")
        second.unlink()


def run(args):
    git = ["git", "--no-optional-locks", "-c", f"safe.directory={ROOT}", "-C", str(ROOT)]
    if Path(os.fsdecode(subprocess.check_output([*git, "rev-parse", "--show-toplevel"]).strip())) != ROOT:
        raise ValueError("Start from a LedgerLens development checkout")
    raw = subprocess.check_output([*git, "ls-files", "--cached", "--others", "--exclude-standard", "-z"])
    versionable = {p for entry in raw.split(b"\0") if entry and source_path(p := Path(os.fsdecode(entry)))}
    requested = {Path(arg) for arg in args}
    if requested - versionable:
        raise ValueError("Only existing, non-private, versionable project source files can be selected")
    files = set()
    failures = []
    for path in sorted(requested or versionable):
        try:
            check_file(path)
        except FileNotFoundError:
            if path in requested:
                failures.append([str(path), "File not present in worktree"])
            continue  # The Git index may still list a deleted or moved file.
        except (OSError, ValueError) as exc:
            failures.append([str(path), exc.strerror if isinstance(exc, OSError) else str(exc)])
            continue
        files.add(path)
    if not files and not failures:
        raise ValueError("No development source files found")
    dirs = {parent for file in files for parent in file.parents}
    for path in sorted(dirs):
        try:
            check_directory(path)
        except OSError as exc:
            failures.append([str(path), exc.strerror or type(exc).__name__])
    return {
        "ok": not failures,
        "uid": os.geteuid(),
        "gid": os.getegid(),
        "files": len(files),
        "directories": len(dirs),
        "failures": failures,
    }


if __name__ == "__main__":
    try:
        result = run(sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError) as err:
        result = {"ok": False, "error": str(err) if isinstance(err, ValueError) else type(err).__name__}
    print(json.dumps(result))
    sys.exit(0 if result["ok"] else 1)
