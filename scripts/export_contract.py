"""Generate the SQL and authenticated OpenAPI artifacts without touching a live database."""

import json
import tempfile
from pathlib import Path

from ledgerlens.api import create_app
from ledgerlens.db import meta
from ledgerlens.settings import Settings
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        app = create_app(Settings("sqlite:///:memory:", path / "files", path / "users"))
        spec = app.openapi()
        app.state.db.dispose()
    target = ROOT / "docs"
    (target / "openapi.json").write_text(json.dumps(spec, indent=2) + "\n")
    dialect = postgresql.dialect()
    sql = ["-- Initial schema: PostgreSQL. Generated from ledgerlens.db.meta; do not edit by hand."]
    for t in meta.sorted_tables:
        sql.append(str(CreateTable(t).compile(dialect=dialect)).strip() + ";")
        for ix in sorted(t.indexes, key=lambda i: i.name):
            sql.append(str(CreateIndex(ix).compile(dialect=dialect)) + ";")
    ddl = "\n".join(line.rstrip() for line in "\n\n".join(sql).splitlines())
    (target / "schema-postgres.sql").write_text(ddl + "\n")
    print(f"Exported {len(meta.tables)} tables and {len(spec['paths'])} API paths.")
