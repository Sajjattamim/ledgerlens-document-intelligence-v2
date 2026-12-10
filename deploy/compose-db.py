"""One-shot jobs for a dedicated Compose PostgreSQL cluster. Never rotate an existing login."""

import argparse
import os
import sys
from pathlib import Path

import psycopg
from ledgerlens import assistant_actions, db, integrations, operations  # noqa: F401 -- register additive tables
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

ADMIN = "ledgerlens"  # Also the historical Compose initdb user and database owner.
MIGRATOR = "ledgerlens_migrator"
FILES = {
    ADMIN: "postgres_password",
    MIGRATOR: "postgres_migrator_password",
    "ledgerlens_api": "postgres_api.conf",
    "ledgerlens_worker": "postgres_worker.conf",
}
SEQUENCES = {
    "schema_version_version_seq",
    "events_id_seq",
    "revisions_id_seq",
    "integration_key_audit_id_seq",
    "integration_feed_id_seq",
}

# No default grants on future objects. Add grants here alongside new operations.
GRANTS = """
GRANT SELECT ON schema_version, documents, pages, invoices, processing_runs TO ledgerlens_api, ledgerlens_worker;
GRANT SELECT ON events, revisions, reconciliations, browser_sessions, assistant_proposals,
    integration_keys, integration_key_audit, integration_feed, processing_candidates TO ledgerlens_api;
GRANT INSERT ON documents, events, revisions, reconciliations, browser_sessions, assistant_proposals,
    integration_keys, integration_key_audit, integration_feed, processing_runs TO ledgerlens_api;
GRANT UPDATE (status, stage, error, attempts, lease_id, lease_until, pages_done, needs_review)
    ON documents TO ledgerlens_api;
GRANT UPDATE (fields, version, issues, identity) ON invoices TO ledgerlens_api;
GRANT UPDATE (last_seen) ON browser_sessions TO ledgerlens_api;
GRANT UPDATE (window_bucket, window_count, last_used_at, revoked_at) ON integration_keys TO ledgerlens_api;
GRANT DELETE ON browser_sessions, assistant_proposals, integration_key_audit TO ledgerlens_api;
GRANT USAGE ON SEQUENCE events_id_seq, revisions_id_seq, integration_key_audit_id_seq, integration_feed_id_seq
    TO ledgerlens_api;
GRANT INSERT ON pages, invoices, events, processing_candidates TO ledgerlens_worker;
GRANT SELECT (id) ON events TO ledgerlens_worker;
GRANT USAGE ON SEQUENCE events_id_seq TO ledgerlens_worker;
GRANT UPDATE (status, stage, error, attempts, lease_id, lease_until, pages_done, invoice_count, needs_review)
    ON documents TO ledgerlens_worker;
GRANT UPDATE (issues) ON invoices TO ledgerlens_worker;
GRANT UPDATE (status, stage, stage_at, started_at, finished_at, attempts, lease_id, lease_until, pages_done,
    invoice_count, unmatched_current, error) ON processing_runs TO ledgerlens_worker;
"""


class SetupError(ValueError):
    """Operator-safe diagnostics, never include a credential or SQL text."""


def read_password(directory, role):
    value = (directory / FILES[role]).read_text().rstrip("\r\n")
    if role in db.COMPOSE_RUNTIME:
        # Only the generated libpq service-file shape; don't accept extra connection options.
        prefix = f"[{role}]\npassword="
        if not value.startswith(prefix) or "\n" in value[len(prefix) :]:
            raise SetupError(f"Invalid {role} service file; restore it before startup.")
        value = value[len(prefix) :]
    return value


def login(role, passwords):
    return psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.getenv("PGPORT", "5432"),
        dbname=ADMIN,
        user=role,
        password=passwords[role],
        passfile=os.devnull,
        options="-c search_path=public",
        connect_timeout=10,
    )


def ensure_role(conn, role, passwords):
    existing = conn.execute(
        """
        SELECT rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
          AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid OR roleid = r.oid)
        FROM pg_roles r WHERE rolname = %s
    """,
        (role,),
    ).fetchone()
    if existing is not None:
        if not existing[0]:
            raise SetupError(f"Unexpected attributes or membership on {role}; review manually.")
        # Never reset a password to match a missing/replaced host file. Test the mounted file instead.
        with login(role, passwords) as check:
            if not check.pgconn.used_password:
                raise SetupError("Password authentication is required for Compose role checks.")
        return
    verifier = conn.pgconn.encrypt_password(
        passwords[role].encode(), role.encode(), b"scram-sha-256"
    ).decode()
    conn.execute(
        sql.SQL(
            "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT "
            "NOREPLICATION NOBYPASSRLS PASSWORD {}"
        ).format(sql.Identifier(role), sql.Literal(verifier))
    )


def legacy_tables(conn, adopt):
    rows = conn.execute("""
        SELECT relname, relkind::text, relowner::regrole::text FROM pg_class
        WHERE relnamespace = 'public'::regnamespace AND relkind NOT IN ('i', 'I')
    """).fetchall()
    old = []
    for name, kind, owner in rows:
        if not ((kind == "r" and name in db.meta.tables) or (kind == "S" and name in SEQUENCES)):
            raise SetupError(
                "Unexpected relation in public; review the dedicated database before proceeding."
            )
        if owner == ADMIN and adopt:
            if kind == "r":
                old.append(name)
        elif owner != MIGRATOR:
            raise SetupError(
                "Unexpected or legacy object owner. Follow docs/compose-upgrade.md before adoption."
            )
    if old and (
        "schema_version" not in old
        or conn.execute("SELECT version FROM public.schema_version").fetchall() != [(1,)]
    ):
        raise SetupError("Not a supported legacy schema version; migration review required.")
    return old


def provision(passwords, adopt):
    with login(ADMIN, passwords) as conn:
        conn.execute("SET LOCAL search_path = pg_catalog")
        conn.execute("SELECT pg_advisory_xact_lock(553190220)")
        if (
            not conn.pgconn.used_password
            or not conn.execute("""
            SELECT current_user = 'ledgerlens' AND datdba = current_user::regrole
            FROM pg_database WHERE datname = current_database()
        """).fetchone()[0]
        ):
            raise SetupError("Expected the dedicated Compose database owner using password authentication.")
        old = legacy_tables(conn, adopt)
        # Keep SCRAM verifiers out of PostgreSQL statement/duration/error logging as well as client output.
        conn.execute("SET LOCAL log_statement = 'none'")
        conn.execute("SET LOCAL log_min_duration_statement = -1")
        conn.execute("SET LOCAL log_min_duration_sample = -1")
        conn.execute("SET LOCAL log_transaction_sample_rate = 0")
        conn.execute("SET LOCAL log_min_error_statement = 'panic'")
        for role in (MIGRATOR, "ledgerlens_api", "ledgerlens_worker"):
            ensure_role(conn, role, passwords)
        conn.execute(
            "REVOKE ALL ON DATABASE ledgerlens FROM PUBLIC, ledgerlens_api, ledgerlens_worker, ledgerlens_migrator"
        )
        conn.execute(
            "GRANT CONNECT ON DATABASE ledgerlens TO ledgerlens_api, ledgerlens_worker, ledgerlens_migrator"
        )
        conn.execute(
            "REVOKE ALL ON SCHEMA public FROM PUBLIC, ledgerlens_api, ledgerlens_worker, ledgerlens_migrator"
        )
        conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO ledgerlens_migrator")
        conn.execute("GRANT USAGE ON SCHEMA public TO ledgerlens_api, ledgerlens_worker")
        for table in old:
            # PostgreSQL transfers this table's indexes and *owned* SERIAL sequences with it.
            conn.execute(
                sql.SQL("ALTER TABLE public.{} OWNER TO ledgerlens_migrator").format(sql.Identifier(table))
            )
        legacy_tables(conn, adopt=False)


def migrate(passwords):
    engine = create_engine("postgresql+psycopg://", creator=lambda: login(MIGRATOR, passwords))
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL search_path = public")
            db.initialize_schema(conn)
            for kind in ("TABLES", "SEQUENCES"):
                conn.exec_driver_sql(
                    f"REVOKE ALL ON ALL {kind} IN SCHEMA public FROM PUBLIC, ledgerlens_api, ledgerlens_worker"
                )
            for grant in GRANTS.split(";"):
                if grant.strip():
                    conn.exec_driver_sql(grant)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", choices=("provision", "migrate"))
    parser.add_argument(
        "--adopt-legacy", action="store_true", help="transfer only reviewed v1 application tables"
    )
    parser.add_argument("--secrets-dir", type=Path, default=Path("/run/secrets"))
    args = parser.parse_args()
    if args.adopt_legacy and args.job != "provision":
        parser.error("--adopt-legacy is only valid with provision")
    roles = FILES if args.job == "provision" else (MIGRATOR,)
    passwords = {role: read_password(args.secrets_dir, role) for role in roles}
    if not all(passwords.values()) or len(set(passwords.values())) != len(passwords):
        raise SetupError("Each role requires a separate, nonempty password file.")
    if args.job == "provision":
        provision(passwords, args.adopt_legacy)
    else:
        migrate(passwords)


if __name__ == "__main__":
    try:
        main()
    except SetupError as exc:
        sys.exit(str(exc))
    except (OSError, UnicodeError, psycopg.Error, SQLAlchemyError, RuntimeError) as exc:
        # In particular, never print a failed CREATE ROLE statement/params or a traceback containing a DSN.
        sys.exit(
            f"Compose database setup failed ({type(exc).__name__}); check role files, schema and ownership."
        )
