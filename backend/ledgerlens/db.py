"""Schema v1. Documents double as an atomically claimed queue; no unsafe dual-write to a broker."""

import os
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    insert,
    inspect,
    select,
    text,
)

meta = MetaData()
versions = Table("schema_version", meta, Column("version", Integer, primary_key=True))

# Additive table; older workers do not need to understand browser identities.
browser_sessions = Table(
    "browser_sessions",
    meta,
    Column("token_hash", String(64), primary_key=True),
    Column("username", String(80), nullable=False, index=True),
    Column("account_version", String(64), nullable=False),
    Column("issued_at", Float, nullable=False),
    Column("last_seen", Float, nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
)


def uid():
    return str(uuid4())


def stamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def ident():
    return Column("id", String(36), primary_key=True, default=uid)


def doc_ref():
    return Column(
        "document_id", String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )


documents = Table(
    "documents",
    meta,
    ident(),
    Column("filename", String(200), nullable=False),
    Column("format", String(8), nullable=False),
    Column("sha256", String(64), unique=True, nullable=False),
    Column("bytes", Integer, nullable=False),
    Column("created_at", String(32), nullable=False, default=stamp),
    Column("status", String(16), nullable=False, default="queued", index=True),
    Column("stage", String(40), nullable=False, default="queued"),
    Column("pages_done", Integer, nullable=False, default=0),
    Column("invoice_count", Integer, nullable=False, default=0),
    Column("needs_review", Boolean, nullable=False, default=False, index=True),
    Column("error", String(400)),
    Column("attempts", Integer, nullable=False, default=0),
    Column("lease_id", String(36)),
    Column("lease_until", Float),
)
pages = Table(
    "pages",
    meta,
    ident(),
    doc_ref(),
    Column("number", Integer, nullable=False),
    Column("label", String(300), nullable=False),
    Column("method", String(32), nullable=False),
    Column("text", Text, nullable=False),
    Column("details", JSON, nullable=False),
    Column("embedding", JSON),
    UniqueConstraint("document_id", "number"),
)
invoices = Table(
    "invoices",
    meta,
    ident(),
    doc_ref(),
    Column("original_fields", JSON, nullable=False),
    Column("fields", JSON, nullable=False),
    Column("line_items", JSON, nullable=False),
    Column("evidence", JSON, nullable=False),
    Column("issues", JSON, nullable=False),
    Column("method", String(120), nullable=False),
    Column("first_page", Integer, nullable=False),
    Column("last_page", Integer, nullable=False),
    Column("version", Integer, nullable=False, default=1),
    Column("identity", String(64), index=True),
)
events = Table(
    "events",
    meta,
    Column("id", Integer, primary_key=True),
    doc_ref(),
    Column("at", String(32), default=stamp, nullable=False),
    Column("stage", String(40), nullable=False),
    Column("message", String(400), nullable=False),
)
revisions = Table(
    "revisions",
    meta,
    Column("id", Integer, primary_key=True),
    Column("invoice_id", String(36), ForeignKey("invoices.id"), nullable=False, index=True),
    Column("at", String(32), nullable=False, default=stamp),
    Column("actor", String(100), nullable=False),
    Column("reason", String(400), nullable=False),
    Column("before", JSON, nullable=False),
    Column("after", JSON, nullable=False),
    Column("version", Integer, nullable=False),
)
comparisons = Table(
    "reconciliations",
    meta,
    ident(),
    Column("left_id", String(36), ForeignKey("invoices.id"), nullable=False),
    Column("right_id", String(36), ForeignKey("invoices.id"), nullable=False),
    Column("left_version", Integer, nullable=False),
    Column("right_version", Integer, nullable=False),
    Column("at", String(32), nullable=False, default=stamp),
    Column("actor", String(100), nullable=False),
    Column("result", JSON, nullable=False),
)
Index("ix_docs_claim", documents.c.status, documents.c.lease_until, documents.c.created_at)


COMPOSE_RUNTIME = {"ledgerlens_api", "ledgerlens_worker"}


def connect(settings):
    settings.storage.mkdir(parents=True, exist_ok=True, mode=0o700)
    sqlite = settings.database.startswith("sqlite:")
    engine = create_engine(
        settings.database,
        pool_pre_ping=True,
        connect_args={"check_same_thread": False, "timeout": 25} if sqlite else {},
    )
    if sqlite:

        @event.listens_for(engine, "connect")
        def pragmas(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")

    return engine


def initialize(engine):
    with engine.begin() as c:
        if (role := os.getenv("LEDGERLENS_COMPOSE_ROLE")) is None:
            return initialize_schema(c)  # Existing native / SQLite behavior.
        if role not in COMPOSE_RUNTIME or c.dialect.name != "postgresql":
            raise RuntimeError("Invalid Compose runtime database identity.")
        c.exec_driver_sql("SET TRANSACTION READ ONLY")
        safe = c.execute(
            text("""
            SELECT session_user = :role AND current_user = session_user
               AND current_database() = 'ledgerlens' AND current_schema() = 'public'
               AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
               AND NOT has_database_privilege(current_database(), 'CREATE,TEMP')
               AND NOT EXISTS (SELECT FROM pg_namespace WHERE has_schema_privilege(oid, 'CREATE'))
               AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
               AND NOT EXISTS (SELECT FROM pg_shdepend WHERE refclassid = 'pg_authid'::regclass
                               AND refobjid = r.oid AND deptype = 'o')
            FROM pg_roles r WHERE rolname = current_user
        """),
            {"role": role},
        ).scalar_one()
        if not safe:
            raise RuntimeError("Refusing unexpected or privileged Compose runtime database role.")
        if not meta.tables.keys() <= set(inspect(c).get_table_names(schema="public")):
            raise RuntimeError("Incomplete Compose database schema; run schema-init.")
        if c.execute(select(versions.c.version)).scalars().all() != [1]:
            raise RuntimeError("Unknown database schema version; migration required.")


def initialize_schema(c):
    if c.dialect.name == "postgresql":
        c.execute(text("SELECT pg_advisory_xact_lock(553190220)"))
    meta.create_all(c)
    v = c.execute(select(versions.c.version)).scalars().all()
    if not v:
        c.execute(insert(versions).values(version=1))
    elif v != [1]:
        raise RuntimeError("Unknown database schema version; migration required.")


def record(c, doc_id, stage, message):
    c.execute(insert(events).values(document_id=doc_id, stage=stage, message=message))
