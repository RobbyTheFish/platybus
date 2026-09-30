"""PostgreSQL connector (strategy *attach*, DuckDB ``postgres`` extension).

URL::

    postgres://user:${PG_PASSWORD}@host:5432/dbname?sslmode=require&schema=public

Credentials go into a DuckDB secret (never into the ATTACH path, which is visible in
``duckdb_databases()``); other query parameters are libpq options.
"""

from __future__ import annotations

from typing import ClassVar

import duckdb

from platybus.connectors.base import ParsedUrl, ReadRequest
from platybus.connectors.common import Dialect, wrap_with_filter
from platybus.connectors.database import DatabaseConnector, secret_name
from platybus.connectors.registry import register
from platybus.errors import ConfigError
from platybus.sqlutil import quote_ident, quote_literal

#: libpq keywords accepted as URL query parameters.
LIBPQ_OPTIONS = frozenset(
    {
        "sslmode",
        "sslrootcert",
        "sslcert",
        "sslkey",
        "sslcrl",
        "connect_timeout",
        "application_name",
        "options",
        "target_session_attrs",
        "keepalives",
        "keepalives_idle",
        "gssencmode",
    }
)
#: Options consumed by Platybus/DuckDB itself.
PLATYBUS_OPTIONS = frozenset({"schema"})
DEFAULT_CONNECT_TIMEOUT = "10"


def libpq_value(value: str) -> str:
    """Quote a libpq keyword/value DSN value when needed."""
    if value and all(c.isalnum() or c in "._-/:" for c in value):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


@register
class PostgresConnector(DatabaseConnector):
    """Attach a PostgreSQL database read-only; queries run remotely via ``postgres_query``."""

    scheme: ClassVar[tuple[str, ...]] = ("postgres", "postgresql")
    extension = "postgres"
    dialect: ClassVar[Dialect] = "postgres"
    default_schema = "public"

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        url.require_known_options(set(LIBPQ_OPTIONS | PLATYBUS_OPTIONS))
        if not url.path.strip("/"):
            raise ConfigError(f"{url.masked}: database name is missing (postgres://host/db)")
        if "/" in url.path.strip("/"):
            raise ConfigError(f"{url.masked}: expected a single database name in the path")

    @property
    def database(self) -> str:
        return self.url.path.strip("/")

    def _schema_for(self) -> str:
        return self.url.option("schema") or self.default_schema

    def dsn_options(self) -> str:
        """Non-secret libpq options for the ATTACH path (``sslmode=require ...``)."""
        opts = {k: v for k, v in self.url.params.items() if k in LIBPQ_OPTIONS}
        opts.setdefault("connect_timeout", DEFAULT_CONNECT_TIMEOUT)
        return " ".join(f"{k}={libpq_value(v)}" for k, v in sorted(opts.items()))

    def secret_sql(self, alias: str) -> str:
        options = ["TYPE postgres", f"DATABASE {quote_literal(self.database)}"]
        if self.url.host:
            options.append(f"HOST {quote_literal(self.url.host)}")
        if self.url.port:
            options.append(f"PORT {int(self.url.port)}")
        if self.url.username:
            options.append(f"USER {quote_literal(self.url.username)}")
        if self.url.password:
            options.append(f"PASSWORD {quote_literal(self.url.password)}")
        return f"CREATE OR REPLACE SECRET {quote_ident(secret_name(alias))} ({', '.join(options)})"

    def attach_sql(self, alias: str) -> str:
        options = ["TYPE postgres", f"SECRET {quote_ident(secret_name(alias))}", "READ_ONLY"]
        schema = self.url.option("schema")
        if schema:
            options.append(f"SCHEMA {quote_literal(schema)}")
        return (
            f"ATTACH {quote_literal(self.dsn_options())} AS {quote_ident(alias)} "
            f"({', '.join(options)})"
        )

    def _attach_as(self, con: duckdb.DuckDBPyConnection, alias: str) -> None:
        con.execute(self.secret_sql(alias))
        con.execute(self.attach_sql(alias))

    def _probe(self, con: duckdb.DuckDBPyConnection, alias: str) -> str:
        row = con.execute(
            f"SELECT * FROM postgres_query({quote_literal(alias)}, 'select version()')"
        ).fetchone()
        version = str(row[0]).split(",", 1)[0] if row else "PostgreSQL"
        return f"connected: {version}"

    def _query_sql(self, query: str, request: ReadRequest) -> str:
        remote = wrap_with_filter(query, request.cursor, self.dialect)
        return f"select * from postgres_query({quote_literal(self.name)}, {quote_literal(remote)})"
