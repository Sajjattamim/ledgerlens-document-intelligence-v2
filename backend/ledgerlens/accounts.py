"""Individual accounts for a single shared finance workspace; no shared default login."""

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=64)
def _derive(salt: bytes, fingerprint: bytes) -> bytes:
    # Bound the number of cached scrypt computations; never retain the plaintext password.
    return hashlib.scrypt(fingerprint, salt=salt, n=16384, r=8, p=1, dklen=32)


def _hash(password: str, salt: bytes) -> bytes:
    # Prehash also bounds scrypt input and avoids keeping plaintext in the cache.
    return _derive(salt, hashlib.sha256(password.encode("utf-8")).digest())


def _entry(path: Path, user: str):
    try:
        entry = json.loads(path.read_text())[user]
        parts = entry.split(":")
        salt, stored = (base64.b64decode(p, validate=True) for p in parts)
        if len(salt) != 16 or len(stored) != 32:
            return None
        return salt, stored, hashlib.sha256(entry.encode("ascii")).hexdigest()
    except (OSError, ValueError, AttributeError, KeyError, TypeError, UnicodeError):
        return None


def account_version(path: Path, user: str) -> str | None:
    entry = _entry(path, user)
    return entry[2] if entry else None


def verify_version(path: Path, user: str, password: str) -> str | None:
    """Return the exact credential version verified, so rotation can't revive an old session."""
    if len(user) > 100 or len(password) > 1024:
        return None
    entry = _entry(path, user)
    salt, wanted, version = entry or (bytes(16), bytes(32), None)
    try:
        matches = hmac.compare_digest(wanted, _hash(password, salt))
    except UnicodeError:
        return None
    return version if matches else None


def verify(path: Path, user: str, password: str) -> bool:
    return verify_version(path, user, password) is not None


def save_user(path: Path, user: str, password: str):
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,80}", user) or not 14 <= len(password) <= 256:
        raise ValueError("Use a simple account name and a unique 14–256 character passphrase.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Serialize admin writes; atomic rename lets readers rotate credentials without restarting.
    import fcntl

    with os.fdopen(os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        users = json.loads(path.read_text()) if path.exists() else {}
        salt = secrets.token_bytes(16)
        users[user] = ":".join(base64.b64encode(x).decode() for x in (salt, _hash(password, salt)))
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "w") as out:
                json.dump(users, out)
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)


if __name__ == "__main__":
    from .settings import Settings

    parser = argparse.ArgumentParser(description="Add or rotate one local team account.")
    parser.add_argument("user")
    args = parser.parse_args()
    pw = getpass.getpass("New password (minimum 14 characters): ")
    if pw != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match.")
    save_user(Settings.from_env().users, args.user, pw)
    print("Account saved.")
