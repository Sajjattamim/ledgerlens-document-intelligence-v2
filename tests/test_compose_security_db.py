"""Compose runtime must verify an existing schema, never bootstrap a fallback database."""

import os
import secrets as random_secrets
import subprocess
import sys
import tempfile
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from ledgerlens import db
from ledgerlens.accounts import save_user
from ledgerlens.api import create_app
from ledgerlens.settings import Settings
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL
from sqlalchemy.exc import ProgrammingError

ROOT = Path(__file__).resolve().parents[1]


def runtime_env(name, socket, secrets, data):
    role = f"ledgerlens_{name}"
    url = URL.create(
        "postgresql+psycopg",
        username=role,
        database="ledgerlens",
        query={"host": str(socket), "port": "25948", "passfile": os.devnull},
    )
    return {
        "LEDGERLENS_COMPOSE_ROLE": role,
        "DATABASE_URL": str(url),
        "PGSERVICE": role,
        "PGSERVICEFILE": str(secrets / f"postgres_{name}.conf"),
        "LEDGERLENS_DATA": str(data),
        "LEDGERLENS_LLM_ENABLED": "0",
        "LEDGERLENS_DISABLE_SEMANTIC": "1",
    }


def test_compose_startup_refuses_sqlite_without_creating_any_tables(monkeypatch):
    monkeypatch.setenv("LEDGERLENS_COMPOSE_ROLE", "ledgerlens_api")
    engine = create_engine("sqlite://")
    with pytest.raises(RuntimeError, match="Compose"):
        db.initialize(engine)
    assert not inspect(engine).get_table_names()


@pytest.fixture
def cluster():
    """Never accepts a DSN. Only generated secrets and a new, private Unix socket."""
    if os.getenv("LEDGERLENS_COMPOSE_PG_TEST") != "1":
        pytest.skip("Set LEDGERLENS_COMPOSE_PG_TEST=1 as a non-root user for the private cluster test")
    assert os.geteuid() != 0, "initdb must run as an unprivileged OS user"
    assert not any(k.startswith("PG") for k in os.environ), "Run this test without inherited libpq settings"
    pg = Path(subprocess.check_output(["pg_config", "--bindir"], text=True).strip())
    with tempfile.TemporaryDirectory(prefix="ll-cpg-") as tmp:
        base = Path(tmp)
        socket, data = base / "s", base / "pg"
        socket.mkdir(mode=0o700)
        env = {
            "HOME": tmp,
            "PATH": os.defpath,
            "PGHOST": str(socket),
            "PGPORT": "25948",
            "PGPASSFILE": os.devnull,
            "PYTHONPATH": str(ROOT / "backend"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

        def run(*args, check=True):
            return subprocess.run(args, env=env, cwd=base, capture_output=True, text=True, check=check)

        run(sys.executable, ROOT / "scripts/bootstrap.py", "--data-dir", base)
        secrets = base / "secrets"
        run(
            pg / "initdb",
            "-D",
            data,
            "-U",
            "ledgerlens",
            "--no-locale",
            "-E",
            "UTF8",
            "--auth-local=scram-sha-256",
            "--auth-host=reject",
            f"--pwfile={secrets / 'postgres_password'}",
        )
        run(
            pg / "pg_ctl",
            "-D",
            data,
            "-l",
            base / "server.log",
            "-o",
            f"-k {socket} -p 25948 -c listen_addresses=''",
            "-w",
            "start",
        )
        try:

            def login(database="ledgerlens"):
                return psycopg.connect(
                    dbname=database,
                    user="ledgerlens",
                    password=(secrets / "postgres_password").read_text().strip(),
                    host=str(socket),
                    port=25948,
                    passfile=os.devnull,
                    autocommit=True,
                )

            with login(database="postgres") as admin:
                admin.execute("CREATE DATABASE ledgerlens")

            def setup(*args, check=True):
                return run(
                    sys.executable,
                    ROOT / "deploy/compose-db.py",
                    *args,
                    "--secrets-dir",
                    secrets,
                    check=check,
                )

            yield login, setup, socket, secrets
        finally:
            run(pg / "pg_ctl", "-D", data, "-m", "fast", "-w", "stop")


def test_provision_migrate_and_runtime_privileges(cluster, monkeypatch, tmp_path):
    login, setup, socket, secrets = cluster
    # Start with an older Compose-owned table/sequence and a row that must survive adoption.
    with login() as admin:
        admin.execute("CREATE TABLE public.schema_version (version serial PRIMARY KEY)")
        admin.execute("INSERT INTO public.schema_version VALUES (1)")
    assert setup("provision", check=False).returncode != 0
    with login() as admin:
        assert not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = 'ledgerlens_api'").fetchone()
    assert setup("provision", "--adopt-legacy").returncode == 0
    for _ in range(2):
        setup("provision")
        setup("migrate")
    with login() as admin:
        assert admin.execute("SELECT version FROM schema_version").fetchall() == [(1,)]
        assert admin.execute(
            "SELECT DISTINCT relowner::regrole::text FROM pg_class WHERE relnamespace = 'public'::regnamespace"
        ).fetchall() == [("ledgerlens_migrator",)]
        assert admin.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone() == (True,)

    doc = db.uid()
    for name in ("api", "worker"):
        role = f"ledgerlens_{name}"
        for key, value in runtime_env(name, socket, secrets, tmp_path).items():
            monkeypatch.setenv(key, value)
        cfg = Settings.from_env()
        engine = db.connect(cfg)
        try:
            db.initialize(engine)
            with monkeypatch.context() as wrong:
                wrong.setenv(
                    "LEDGERLENS_COMPOSE_ROLE", "ledgerlens_worker" if name == "api" else "ledgerlens_api"
                )
                with pytest.raises(RuntimeError, match="privileged Compose"):
                    db.initialize(engine)
            with engine.begin() as c:
                assert c.exec_driver_sql("SELECT current_user").scalar_one() == role
                assert not any(
                    c.exec_driver_sql("""
                    SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls,
                           has_database_privilege(current_database(), 'CREATE,TEMP'),
                           has_schema_privilege('public','CREATE'),
                           has_table_privilege('schema_version','INSERT,UPDATE,DELETE,TRUNCATE'),
                           has_table_privilege('documents','TRUNCATE,TRIGGER'),
                           pg_has_role('ledgerlens_migrator', 'MEMBER') FROM pg_roles WHERE rolname=current_user
                """).one()
                )
                if name == "api":
                    assert not any(
                        c.exec_driver_sql("""SELECT has_table_privilege('pages','INSERT'),
                        has_table_privilege('invoices','INSERT'), has_table_privilege('processing_candidates','INSERT'),
                        has_sequence_privilege('schema_version_version_seq','USAGE')""").one()
                    )
                    c.execute(
                        db.documents.insert().values(
                            id=doc, filename="qa.csv", format="csv", sha256="0" * 64, bytes=1
                        )
                    )
                    db.record(c, doc, "queued", "Synthetic upload")
                else:
                    from ledgerlens.worker import claim

                    assert not any(
                        c.exec_driver_sql("""SELECT has_table_privilege('browser_sessions','SELECT'),
                        has_table_privilege('integration_keys','SELECT'), has_table_privilege('assistant_proposals','INSERT'),
                        has_table_privilege('revisions','UPDATE'), has_column_privilege('invoices','fields','UPDATE'),
                        has_sequence_privilege('integration_key_audit_id_seq','USAGE')""").one()
                    )
                    job = claim(cfg, engine)
                    assert job and job["id"] == doc
            with engine.connect() as c, pytest.raises(ProgrammingError) as denied:
                c.exec_driver_sql("SET ROLE ledgerlens")  # No DDL needed to check the admin boundary.
            assert isinstance(denied.value.orig, psycopg.errors.InsufficientPrivilege)
            if name == "worker":
                with login() as admin:
                    admin.execute("GRANT TEMP ON DATABASE ledgerlens TO ledgerlens_worker")
                with pytest.raises(RuntimeError, match="privileged Compose"):
                    db.initialize(engine)
                # v1 has additive tables: a version marker alone is not proof of a complete migration.
                with login() as admin:
                    admin.execute("REVOKE TEMP ON DATABASE ledgerlens FROM ledgerlens_worker")
                    admin.execute("ALTER TABLE pages RENAME TO qa_missing_pages")
                with pytest.raises(RuntimeError, match="schema"):
                    db.initialize(engine)
        finally:
            engine.dispose()


def test_fresh_compose_logins_complete_upload_processing_and_review(cluster, monkeypatch, tmp_path):
    _, setup, socket, secrets = cluster
    setup("provision")
    setup("migrate")
    # A regenerated file must NOT rotate a role. The original must still authenticate.
    file = secrets / "postgres_worker.conf"
    saved = file.rename(secrets / "original")
    wrong = random_secrets.token_urlsafe(32)
    file.write_text(f"[ledgerlens_worker]\npassword={wrong}\n")
    refused = setup("provision", check=False)
    assert refused.returncode != 0 and wrong not in refused.stdout + refused.stderr
    saved.replace(file)

    origin = "https://compose.test"
    for key, value in runtime_env("api", socket, secrets, tmp_path).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("LEDGERLENS_USERS", str(tmp_path / "users.json"))
    monkeypatch.setenv("LEDGERLENS_ORIGIN", origin)
    monkeypatch.setenv("LEDGERLENS_INTEGRATION_ADMINS", "reviewer")
    pw = random_secrets.token_urlsafe(32)
    save_user(Settings.from_env().users, "reviewer", pw)
    with TestClient(create_app(), base_url=origin) as client:
        assert client.get("/health/ready").status_code == 200
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "reviewer", "password": pw},
            headers={"Origin": origin, "X-LedgerLens-Request": "browser"},
        )
        assert login.status_code == 200
        headers = {"Origin": origin, "X-CSRF-Token": login.json()["csrf_token"]}
        invoice = b"invoice_number,supplier_name,currency,total\nQA-201,Synthetic,EUR,12.50\n"
        upload = client.post("/api/v1/documents", headers=headers, files={"files": ("qa.csv", invoice)})
        assert upload.status_code == 202
        subprocess.run(
            [sys.executable, "-m", "ledgerlens.worker", "--once"],
            check=True,
            cwd=tmp_path,
            env={
                **runtime_env("worker", socket, secrets, tmp_path),
                "HOME": str(tmp_path),
                "PATH": os.defpath,
                "PYTHONPATH": str(ROOT / "backend"),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        result = client.get("/api/v1/documents/" + upload.json()["documents"][0]["id"]).json()
        assert result["status"] == "completed"
        edited = client.patch(
            "/api/v1/invoices/" + result["invoices"][0]["id"],
            headers=headers,
            json={"version": 1, "changes": {"total": "13.00"}, "reason": "QA correction"},
        )
        assert edited.status_code == 200 and edited.json()["history"][0]["actor"] == "reviewer"
        key = client.post(
            "/api/v1/integrations/keys",
            headers=headers,
            json={"name": "QA feed", "scopes": ["events:read"], "expires_in_days": 1},
        )
        assert key.status_code == 201
        client.cookies.clear()
        feed = client.get(
            "/api/v1/integrations/events", headers={"Authorization": "Bearer " + key.json()["secret"]}
        )
        assert feed.status_code == 200 and feed.json()["events"][0]["stage"] == "queued"
