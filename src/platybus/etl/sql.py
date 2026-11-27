"""Small helpers for ETL statements on a borrowed engine connection."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal

import duckdb

from platybus.config.secrets import redact
from platybus.errors import PipelineError, QueryTimeoutError
from platybus.sqlutil import quote_ident, quote_qualified
from platybus.stores.base import StoreBackend, TableWriter, TypeMapper

ObjectKind = Literal["table", "view"]


def qualified(lake: str, schema: str, name: str) -> str:
    """Fully-qualified quoted name ``"lake"."schema"."name"`` (works from any connection)."""
    return quote_qualified(lake, schema, name)


def object_kind(
    con: duckdb.DuckDBPyConnection, lake: str, schema: str, name: str
) -> ObjectKind | None:
    """Whether ``schema.name`` exists in the lake as a table or a view."""
    row = con.execute(
        "SELECT 'table' FROM duckdb_tables() WHERE database_name = ? AND schema_name = ? "
        "AND table_name = ? UNION ALL "
        "SELECT 'view' FROM duckdb_views() WHERE database_name = ? AND schema_name = ? "
        "AND view_name = ? AND NOT internal",
        [lake, schema, name, lake, schema, name],
    ).fetchone()
    if row is None:
        return None
    kind: ObjectKind = "view" if row[0] == "view" else "table"
    return kind


def ensure_schema(con: duckdb.DuckDBPyConnection, lake: str, schema: str) -> None:
    exists = con.execute(
        "SELECT 1 FROM duckdb_schemas() WHERE database_name = ? AND schema_name = ?",
        [lake, schema],
    ).fetchone()
    if exists is None:
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {quote_qualified(lake, schema)}")


def drop_if_kind(
    con: duckdb.DuckDBPyConnection, lake: str, schema: str, name: str, keep: ObjectKind
) -> None:
    """Drop ``schema.name`` if it exists with a kind other than ``keep``."""
    kind = object_kind(con, lake, schema, name)
    if kind is not None and kind != keep:
        con.execute(f"DROP {kind.upper()} {qualified(lake, schema, name)}")


def column_list(columns: Iterable[str]) -> str:
    return ", ".join(quote_ident(c) for c in columns)


def scalar(con: duckdb.DuckDBPyConnection, sql: str, params: Sequence[Any] | None = None) -> Any:
    row = con.execute(sql, params or []).fetchone()
    return None if row is None else row[0]


def result_count(con: duckdb.DuckDBPyConnection) -> int | None:
    """Row count reported by the last INSERT/MERGE/CTAS (``None`` if unavailable)."""
    try:
        row = con.fetchone()
    except duckdb.Error:
        return None
    if row is None or not row or not isinstance(row[0], int):
        return None
    return int(row[0])


@contextmanager
def statement_timeout(con: duckdb.DuckDBPyConnection, seconds: float | None) -> Iterator[None]:
    """Interrupt ``con`` after ``seconds``; raises :class:`QueryTimeoutError` on expiry."""
    if not seconds:
        yield
        return
    fired = threading.Event()

    def _interrupt() -> None:
        fired.set()
        con.interrupt()

    timer = threading.Timer(seconds, _interrupt)
    timer.daemon = True
    timer.start()
    try:
        yield
    except duckdb.Error:
        if fired.is_set():
            raise QueryTimeoutError(f"step exceeded its {seconds:g}s timeout") from None
        raise
    finally:
        timer.cancel()


def pipeline_error(prefix: str, exc: BaseException, secrets: Iterable[str]) -> PipelineError:
    """Wrap a driver error with secrets redacted."""
    return PipelineError(f"{prefix}: {redact(str(exc), secrets)}")


def merge_statement(target: str, source_sql: str, keys: list[str]) -> str:
    """``MERGE INTO`` upsert of ``source_sql`` into ``target`` on ``keys``."""
    on = " AND ".join(f"tgt.{quote_ident(k)} = src.{quote_ident(k)}" for k in keys)
    return (
        f"MERGE INTO {target} AS tgt USING (\n{source_sql}\n) AS src ON ({on}) "
        "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
    )


# ---------------------------------------------------------------------- store-aware DDL/DML
# Stores differ in what they support through DuckDB (see StoreCapabilities); these
# helpers pick the statement that works and are the only place that knows the fallbacks.
def storable_select(con: duckdb.DuckDBPyConnection, store: StoreBackend, select_sql: str) -> str:
    """``select_sql`` with the columns ``store`` cannot hold cast to types it can.

    Only stores implementing :class:`~platybus.stores.base.TypeMapper` change anything.
    Returns the query unchanged when no column needs a cast, or when it cannot be
    described (the statement that follows then reports the real error).
    """
    if not isinstance(store, TypeMapper):
        return select_sql
    try:
        described = con.execute(f"DESCRIBE SELECT * FROM (\n{select_sql}\n) AS _src").fetchall()
    except duckdb.Error:
        return select_sql
    columns: list[str] = []
    changed = False
    for row in described:
        name, source_type = str(row[0]), str(row[1])
        target_type = store.storable_type(source_type)
        if target_type == source_type:
            columns.append(quote_ident(name))
        else:
            changed = True
            columns.append(f"CAST({quote_ident(name)} AS {target_type}) AS {quote_ident(name)}")
    if not changed:
        return select_sql
    return f"SELECT {', '.join(columns)} FROM (\n{select_sql}\n) AS _src"


def create_table_as(
    con: duckdb.DuckDBPyConnection, store: StoreBackend, schema: str, name: str, select_sql: str
) -> None:
    """(Re)create ``schema.name`` in ``store`` from a query.

    Uses ``CREATE OR REPLACE TABLE`` where available; otherwise DROP + CREATE, which is
    not atomic: a failure in between leaves the table missing until the next run.
    A store with its own procedure (:class:`~platybus.stores.base.TableWriter`) decides.
    """
    if isinstance(store, TableWriter):
        store.create_table_as(con, schema, name, select_sql)
        return
    select_sql = storable_select(con, store, select_sql)
    target = qualified(store.name, schema, name)
    if store.capabilities.replace_table:
        con.execute(f"CREATE OR REPLACE TABLE {target} AS\n{select_sql}\n")
        return
    con.execute(f"DROP TABLE IF EXISTS {target}")
    con.execute(f"CREATE TABLE {target} AS\n{select_sql}\n")


def create_view(
    con: duckdb.DuckDBPyConnection, store: StoreBackend, schema: str, name: str, select_sql: str
) -> bool:
    """Create or replace a view; ``False`` (nothing done) if the store has no views."""
    if not store.capabilities.views:
        return False
    target = qualified(store.name, schema, name)
    con.execute(f"CREATE OR REPLACE VIEW {target} AS\n{select_sql}\n")
    return True


def insert_into(
    con: duckdb.DuckDBPyConnection, store: StoreBackend, schema: str, name: str, source_sql: str
) -> None:
    """Append the rows of ``source_sql`` to ``schema.name`` (columns matched by name)."""
    target = qualified(store.name, schema, name)
    source_sql = storable_select(con, store, source_sql)
    con.execute(f"INSERT INTO {target} BY NAME SELECT * FROM (\n{source_sql}\n) AS src")


def upsert(
    con: duckdb.DuckDBPyConnection,
    store: StoreBackend,
    schema: str,
    name: str,
    source_sql: str,
    keys: list[str],
) -> None:
    """Insert the rows of ``source_sql`` into ``schema.name``, replacing rows with equal keys."""
    target = qualified(store.name, schema, name)
    source_sql = storable_select(con, store, source_sql)
    if store.capabilities.merge:
        con.execute(merge_statement(target, source_sql, keys))
        return
    cols = column_list(keys)
    source = f"(\n{source_sql}\n) AS src"
    con.execute("BEGIN")
    try:
        con.execute(f"DELETE FROM {target} WHERE ({cols}) IN (SELECT {cols} FROM {source})")
        con.execute(f"INSERT INTO {target} BY NAME SELECT * FROM {source}")
        con.execute("COMMIT")
    except duckdb.Error:
        con.execute("ROLLBACK")
        raise
