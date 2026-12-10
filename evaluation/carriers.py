"""Explicitly fetch (or verify) the two pinned AT&T samples. Never called by default evaluation."""

import argparse
import os
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .common import HERE, read_json, sha256

MANIFEST = HERE / "carrier_manifest.json"
MAX_BYTES = 16 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Carrier URL redirected; review the source before changing the pin.")


def _check_metadata(doc):
    url = urlsplit(doc["url"])
    if url.scheme != "https" or url.netloc != "www.att.com":
        raise ValueError("Only the pinned official carrier host is allowed.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.pdf", doc["path"]):
        raise ValueError("Expected a flat PDF filename.")
    if not (0 < doc["size_bytes"] <= MAX_BYTES and re.fullmatch(r"[a-f0-9]{64}", doc["sha256"])):
        raise ValueError("Invalid size or checksum pin.")


def load_manifest():
    manifest = read_json(MANIFEST)
    for doc in manifest["documents"]:
        _check_metadata(doc)
    return manifest


def verify(doc, path):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size != doc["size_bytes"]
        or sha256(path) != doc["sha256"]
    ):
        raise ValueError(f"Failed integrity check: {path.name} (size or SHA-256).")
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise ValueError(f"Not a PDF: {path.name}")


def fetch_one(doc, dest: Path, *, opener=None, verify_only=False) -> Path:
    _check_metadata(doc)
    path = Path(dest) / doc["path"]
    if verify_only or path.exists() or path.is_symlink():
        verify(doc, path)  # never silently replace a changed local cache entry
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    req = Request(
        doc["url"], headers={"User-Agent": "LedgerLens-evaluation/1.0", "Accept": "application/pdf"}
    )
    opener = opener or build_opener(_NoRedirect()).open
    tmp = None
    try:
        with opener(req, timeout=30) as response, NamedTemporaryFile(dir=dest, delete=False) as stream:
            tmp = Path(stream.name)
            remaining = doc["size_bytes"]
            while chunk := response.read(min(64 * 1024, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError(f"Response exceeds pinned size: {path.name}")
                stream.write(chunk)
        verify(doc, tmp)
        os.replace(tmp, path)
        return path
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dest", required=True, type=Path, help="Local cache directory, preferably outside the checkout"
    )
    parser.add_argument(
        "--verify-only", action="store_true", help="No network; require both exact pinned files"
    )
    args = parser.parse_args()
    try:
        for doc in load_manifest()["documents"]:
            path = fetch_one(doc, args.dest, verify_only=args.verify_only)
            print(f"{doc['sha256']}  {path}")
    except (OSError, URLError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
