"""SQLite connector (strategy *attach*, DuckDB ``sqlite`` extension).

URL (SQLAlchemy convention)::

    sqlite:///relative/path.sqlite      # relative to the project root
    sqlite:////abs/path.sqlite          # absolute POSIX path
    sqlite:///C:/data/legacy.sqlite     # absolute Windows path

The file is attached read-only; its tables live in schema ``main``.
"""

from __future__ import annotations

from typing import ClassVar

import duckdb
import sqlglot
import sqlglot.errors
from sqlglot import exp

from platybus.connectors.base import ParsedUrl, ReadRequest
from platybus.connectors.common import (
    Dialect,
    local_path,
    sqlite_url_path,
    strip_statement,
    wrap_with_filter,
)
from platybus.connectors.database import DatabaseConnector
from platybus.connectors.registry import register
from platybus.errors import ConfigError
from platybus.sqlutil import quote_ident, quote_literal


@register
class SQLiteConnector(DatabaseConnector):
    """Attach a SQLite database file read-only."""

    scheme: ClassVar[tuple[str, ...]] = ("sqlite",)
    extension = "sqlite"
    dialect: ClassVar[Dialect] = "duckdb"
    default_schema = "main"

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        url.require_known_options(set())
        path = sqlite_url_path(url.raw)
        if not path or path == ":memory:":
            raise ConfigError("sqlite:// connection needs a file path, e.g. sqlite:///data/x.db")
        self.path = local_path(path)

    def _attach_as(self, con: duckdb.DuckDBPyConnection, alias: str) -> None:
        if not self.path.is_file():
            raise ConfigError(f"SQLite file not found: {self.path}")
        con.execute(
            f"ATTACH {quote_literal(self.path.as_posix())} AS {quote_ident(alias)} "
            "(TYPE sqlite, READ_ONLY)"
        )

    def _probe(self, con: duckdb.DuckDBPyConnection, alias: str) -> str:
        row = con.execute(
            "SELECT count(*) FROM duckdb_tables() WHERE database_name = ?", [alias]
        ).fetchone()
        return f"connected: {self.path.name} ({row[0] if row else 0} tables)"

    def _query_sql(self, query: str, request: ReadRequest) -> str:
        # ``sqlite_query()`` returns every column as VARCHAR, so the query runs in
        # DuckDB against the attached catalog instead: unqualified table names are
        # qualified with ``<connection>.main`` (column types are preserved).
        inner = qualify_tables(strip_statement(query), self.name, self.default_schema)
        return wrap_with_filter(inner, request.cursor, self.dialect)


def qualify_tables(query: str, catalog: str, schema: str) -> str:
    """Rewrite unqualified table references in a SQLite query to ``catalog.schema.table``."""
    try:
        tree = sqlglot.parse_one(query, read="sqlite")
    except sqlglot.errors.ParseError as exc:
        raise ConfigError(f"cannot parse SQLite source query: {exc}") from None
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not table.name or table.args.get("catalog"):
            continue
        if not table.args.get("db"):
            if table.name.lower() in ctes:
                continue
            table.set("db", exp.to_identifier(schema))
        table.set("catalog", exp.to_identifier(catalog, quoted=True))
    return tree.sql(dialect="duckdb")
