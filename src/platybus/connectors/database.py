"""Shared base for database connectors attached as DuckDB catalogs (strategy *attach*).

The source is attached read-only under an alias equal to the connection name, so it
can be queried as ``<name>.<schema>.<table>`` from ``platybus sql`` and ETL models.
"""

from __future__ import annotations

from typing import ClassVar

import duckdb

from platybus.connectors.base import BaseConnector, ConnectionCheck, ReadRequest
from platybus.connectors.common import (
    Dialect,
    cursor_predicate,
    detach_quietly,
    drop_secret_quietly,
    ensure_extension,
    list_catalog_tables,
    run_check,
)
from platybus.errors import ConfigError
from platybus.sqlutil import quote_ident, split_qualified


def secret_name(alias: str) -> str:
    """Name of the DuckDB secret holding the credentials of ``alias``."""
    return f"platybus_conn_{alias}"


def probe_alias(name: str) -> str:
    """Throwaway alias used by :meth:`DatabaseConnector.test` (never the live one)."""
    return f"platybus_test_{name}"


class DatabaseConnector(BaseConnector):
    """A database reachable through a DuckDB scanner extension."""

    attaches_catalog = True
    #: DuckDB extension providing the scanner (``postgres``, ``mysql``, ``sqlite``).
    extension: ClassVar[str] = ""
    dialect: ClassVar[Dialect] = "duckdb"
    #: Schema used for ``table`` requests without an explicit schema.
    default_schema: ClassVar[str] = "main"

    # -- to implement -------------------------------------------------------------
    def _attach_as(self, con: duckdb.DuckDBPyConnection, alias: str) -> None:
        """ATTACH the source under ``alias`` (read-only)."""
        raise NotImplementedError

    def _probe(self, con: duckdb.DuckDBPyConnection, alias: str) -> str:
        """Cheap query against the attached ``alias``; returns a success message."""
        raise NotImplementedError

    def _query_sql(self, query: str, request: ReadRequest) -> str:
        """DuckDB SELECT running a source-dialect ``query`` remotely."""
        raise NotImplementedError

    def _schema_for(self) -> str:
        return self.default_schema

    # -- Connector ----------------------------------------------------------------
    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        ensure_extension(con, self.extension)
        # Re-attach so a changed URL replaces the old attachment (the engine calls this
        # once per connection name + URL).
        detach_quietly(con, self.name)
        self._attach_as(con, self.name)

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        alias = probe_alias(self.name)

        def probe() -> str:
            ensure_extension(con, self.extension)
            detach_quietly(con, alias)
            try:
                self._attach_as(con, alias)
                return self._probe(con, alias)
            finally:
                detach_quietly(con, alias)
                drop_secret_quietly(con, secret_name(alias))

        return run_check(self.url, probe)

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        return list_catalog_tables(con, self.name, prefix)

    def source_sql(self, request: ReadRequest) -> str:
        if request.query and request.table:
            raise ConfigError("set either query or table, not both")
        if request.path:
            raise ConfigError(f"{self.url.scheme}:// sources take query or table, not path")
        if request.query:
            return self._query_sql(request.query, request)
        if request.table:
            try:
                schema, table = split_qualified(request.table, default_schema=self._schema_for())
            except ValueError as exc:
                raise ConfigError(str(exc)) from None
            sql = (
                f"select * from {quote_ident(self.name)}.{quote_ident(schema)}.{quote_ident(table)}"
            )
            predicate = cursor_predicate(request.cursor)
            return f"{sql} where {predicate}" if predicate else sql
        raise ConfigError(f"{self.url.scheme}:// source needs query or table")
