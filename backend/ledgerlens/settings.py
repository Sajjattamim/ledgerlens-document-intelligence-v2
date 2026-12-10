import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database: str
    storage: Path
    users: Path
    max_file: int = 32 * 1024 * 1024
    max_request: int = 64 * 1024 * 1024
    max_files: int = 12
    lease_seconds: int = 900

    @classmethod
    def from_env(cls):
        home = Path(os.getenv("LEDGERLENS_DATA", "var")).resolve()
        db = os.getenv("DATABASE_URL")
        if not db and (source := os.getenv("LEDGERLENS_DB_PASSWORD_FILE")):
            from sqlalchemy.engine import URL

            secret = Path(source).read_text().rstrip("\r\n")
            if not secret:
                raise ValueError("Database password secret is empty.")
            db = URL.create(
                "postgresql+psycopg",
                username="ledgerlens",
                password=secret,
                host=os.getenv("DATABASE_HOST", "db"),
                database="ledgerlens",
            ).render_as_string(hide_password=False)
        return cls(
            db or f"sqlite:///{home}/ledgerlens.db",
            home / "uploads",
            Path(os.getenv("LEDGERLENS_USERS", str(home / "users.json"))),
        )
