"""Platybus service tables in the ``platybus_meta`` schema of the lake.

DuckLake has no primary keys or unique constraints; writers keep rows unique by key.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

META_SCHEMA = "platybus_meta"

#: table -> [(column, DuckDB type)]
META_TABLES: dict[str, list[tuple[str, str]]] = {
    # One row per pipeline run; status: queued | running | success | failed | cancelled.
    "runs": [
        ("run_id", "VARCHAR"),
        ("pipeline", "VARCHAR"),
        ("trigger", "VARCHAR"),
        ("status", "VARCHAR"),
        ("started_at", "TIMESTAMPTZ"),
        ("finished_at", "TIMESTAMPTZ"),
        ("error", "VARCHAR"),
        ("stats", "VARCHAR"),  # JSON document with per-step statistics
        ("log", "VARCHAR"),
    ],
    # High-water mark per incremental extract target.
    "watermarks": [
        ("pipeline", "VARCHAR"),
        ("target", "VARCHAR"),
        ("cursor_column", "VARCHAR"),
        ("value", "VARCHAR"),
        ("value_type", "VARCHAR"),
        ("updated_at", "TIMESTAMPTZ"),
    ],
}


#: Conventional data schemas created in the primary store of every project.
DATA_SCHEMAS = ("raw", "staging", "marts")


def _ddl(con: Any, sql: str) -> None:
    """Run DDL that may race with another process doing the same (conflict = fine)."""
    import duckdb

    from platybus.errors import CatalogError

    try:
        con.execute(sql)
    except duckdb.Error as exc:
        text = str(exc).lower()
        if "already exists" not in text and "conflict" not in text:
            raise CatalogError(f"store bootstrap failed: {exc}") from exc


def ensure_schemas(con: Any, catalog: str, schemas: Iterable[str]) -> None:
    """Create ``schemas`` in ``catalog`` if they are missing."""
    from platybus.sqlutil import quote_qualified

    existing = {
        row[0]
        for row in con.execute(
            "SELECT schema_name FROM duckdb_schemas() WHERE database_name = ?", [catalog]
        ).fetchall()
    }
    for schema in schemas:
        if schema not in existing:
            _ddl(con, f"CREATE SCHEMA IF NOT EXISTS {quote_qualified(catalog, schema)}")


def ensure_meta(con: Any, catalog: str) -> None:
    """Create the ``platybus_meta`` schema and service tables in ``catalog``."""
    from platybus.sqlutil import quote_ident, quote_qualified

    ensure_schemas(con, catalog, [META_SCHEMA])
    tables = {
        row[0]
        for row in con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE database_name = ? AND schema_name = ?",
            [catalog, META_SCHEMA],
        ).fetchall()
    }
    for table, columns in META_TABLES.items():
        if table in tables:
            continue
        cols = ", ".join(f"{quote_ident(c)} {t}" for c, t in columns)
        _ddl(
            con,
            f"CREATE TABLE IF NOT EXISTS {quote_qualified(catalog, META_SCHEMA, table)} ({cols})",
        )
