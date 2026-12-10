"""Provision or verify LedgerLens's pinned local search model (stdlib only)."""

import argparse
import sys
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from ledgerlens.retrieval import (
    MODEL_FILES,
    MODEL_REPO,
    MODEL_REVISION,
    SearchUnavailable,
    model_directory,
    verify_model_file,
)


def provision(directory: Path, *, verify_only: bool = False, opener=urlopen) -> None:
    for name, (size, digest) in MODEL_FILES.items():
        path = directory / name
        try:
            verify_model_file(path, size, digest)
            continue
        except SearchUnavailable:
            if verify_only:
                raise

        # Never expose partial model bytes to a concurrently starting worker.
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/{name}"
        temporary = None
        try:
            with (
                opener(url, timeout=60) as source,
                NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as dest,
            ):
                temporary = Path(dest.name)
                count = 0
                while block := source.read(1024 * 1024):
                    count += len(block)
                    if count > size:
                        raise SearchUnavailable(f"Download exceeds pinned size: {name}")
                    dest.write(block)
            verify_model_file(temporary, size, digest)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, default=model_directory())
    parser.add_argument("--verify-only", action="store_true", help="Check local files; never download.")
    args = parser.parse_args()
    try:
        provision(args.model_dir.expanduser(), verify_only=args.verify_only)
    except (SearchUnavailable, OSError, HTTPException) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Verified {MODEL_REPO}@{MODEL_REVISION} in {args.model_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
