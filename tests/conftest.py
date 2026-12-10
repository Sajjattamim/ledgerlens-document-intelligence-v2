"""Default to fresh SQLite; only the checkout’s private, Unix-socket test cluster is opt-in."""

import os
import re
import uuid
from pathlib import Path

import pytest


@pytest.fixture
def auth_database(tmp_path):
    if os.getenv("LEDGERLENS_ISOLATED_PG") != "1":
        return f"sqlite:///{tmp_path}/auth.db"
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import URL

    socket = Path(os.environ["PGHOST"]).resolve()
    base = Path(os.environ.get("TMPDIR", str(Path.home() / ".cache"))).resolve()
    if (
        socket.parent.parent != base
        or not re.fullmatch(r"ledgerlens-pg-check\.[a-zA-Z0-9]+", socket.parent.name)
        or socket.name != "s"
        or os.getenv("PGUSER") != "qa"
        or os.getenv("PGPORT") != "25947"
    ):
        raise RuntimeError(
            "Refusing to use anything except the isolated check_postgres_auth.sh test cluster."
        )
    schema = "t_" + uuid.uuid4().hex
    with psycopg.connect(
        dbname="authcheck", host=str(socket), port=25947, user="qa", password="", passfile="/dev/null"
    ) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    return URL.create(
        "postgresql+psycopg",
        username="qa",
        database="authcheck",
        query={
            "host": str(socket),
            "port": "25947",
            "options": f"-c search_path={schema}",
            "passfile": "/dev/null",
        },
    ).render_as_string(hide_password=False)
