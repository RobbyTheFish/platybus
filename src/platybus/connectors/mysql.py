"""MySQL / MariaDB connector (strategy *attach*, DuckDB ``mysql`` extension).

URL::

    mysql://user:${MYSQL_PASSWORD}@host:3306/dbname?ssl_mode=required

Credentials go into a DuckDB secret; ``ssl_*`` query parameters are passed to the
MySQL client. MySQL databases appear as schemas of the attached catalog.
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

MYSQL_OPTIONS = frozenset(
    {
        "ssl_mode",
        "ssl_ca",
        "ssl_capath",
        "ssl_cert",
        "ssl_key",
        "ssl_cipher",
        "ssl_crl",
        "ssl_crlpath",
        "socket",
    }
)


@register
class MySQLConnector(DatabaseConnector):
    """Attach a MySQL database read-only; queries run remotely via ``mysql_query``."""

    scheme: ClassVar[tuple[str, ...]] = ("mysql", "mariadb")
    extension = "mysql"
    dialect: ClassVar[Dialect] = "mysql"

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        url.require_known_options(set(MYSQL_OPTIONS))
        if not url.path.strip("/"):
            raise ConfigError(f"{url.masked}: database name is missing (mysql://host/db)")
        if "/" in url.path.strip("/"):
            raise ConfigError(f"{url.masked}: expected a single database name in the path")
        for key, value in url.params.items():
            if not value or any(c.isspace() for c in value):
                raise ConfigError(f"{url.scheme}:// option {key!r} must be a non-empty word")

    @property
    def database(self) -> str:
        return self.url.path.strip("/")

    def _schema_for(self) -> str:
        return self.database

    def secret_sql(self, alias: str) -> str:
        options = [
            "TYPE mysql",
            f"DATABASE {quote_literal(self.database)}",
            f"HOST {quote_literal(self.url.host or 'localhost')}",
            f"PORT {int(self.url.port or 3306)}",
        ]
        if self.url.username:
            options.append(f"USER {quote_literal(self.url.username)}")
        if self.url.password:
            options.append(f"PASSWORD {quote_literal(self.url.password)}")
        return f"CREATE OR REPLACE SECRET {quote_ident(secret_name(alias))} ({', '.join(options)})"

    def attach_sql(self, alias: str) -> str:
        path = " ".join(f"{k}={v}" for k, v in sorted(self.url.params.items()))
        return (
            f"ATTACH {quote_literal(path)} AS {quote_ident(alias)} "
            f"(TYPE mysql, SECRET {quote_ident(secret_name(alias))}, READ_ONLY)"
        )

    def _attach_as(self, con: duckdb.DuckDBPyConnection, alias: str) -> None:
        con.execute(self.secret_sql(alias))
        con.execute(self.attach_sql(alias))

    def _probe(self, con: duckdb.DuckDBPyConnection, alias: str) -> str:
        row = con.execute(
            f"SELECT * FROM mysql_query({quote_literal(alias)}, 'select version()')"
        ).fetchone()
        return f"connected: MySQL {row[0] if row else ''}".rstrip()

    def _query_sql(self, query: str, request: ReadRequest) -> str:
        remote = wrap_with_filter(query, request.cursor, self.dialect)
        return f"select * from mysql_query({quote_literal(self.name)}, {quote_literal(remote)})"
