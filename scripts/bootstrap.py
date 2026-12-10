import argparse
import os
import secrets
import stat
from pathlib import Path


def bootstrap(home: Path):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = home / "secrets"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink():
        raise SystemExit("Refusing a symlinked secrets directory.")
    directory.chmod(0o700)
    created = False
    for name in ("postgres_password", "postgres_migrator_password"):
        created |= ensure_password(directory / name)
    for service in ("api", "worker"):
        created |= ensure_password(directory / f"postgres_{service}.conf", f"ledgerlens_{service}")
    return created


def ensure_password(target: Path, service=None):
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise SystemExit(f"Existing {target.name} is empty or invalid. Restore it before startup.")
        return False
    with os.fdopen(fd, "w") as out:
        # libpq reads its password directly; the runtime DSN, argv and environment contain no value.
        if service:
            out.write(f"[{service}]\npassword=")
        out.write(secrets.token_urlsafe(40) + "\n")
        out.flush()
        # Compose mounts this individual file, not the 0700 host directory, into the isolated service containers.
        os.fchmod(out.fileno(), 0o444)
    return True


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Prepare missing Compose secret files; never read or rotate an existing password."
    )
    p.add_argument("--data-dir", type=Path, default=Path("var"))
    fresh = bootstrap(p.parse_args().data_dir)
    print(
        "Missing database password files created." if fresh else "Existing database password files retained."
    )
