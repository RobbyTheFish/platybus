"""ClickHouse connector (strategy *read*, ``clickhouse-connect`` over the HTTP interface).

URL::

    clickhouse://user:${CH_PASSWORD}@host:8123/database?secure=true&compress=lz4

Why *read* and not *attach*: DuckDB has no core extension that attaches a ClickHouse
server, and Platybus does not depend on community extensions for a connector that must
install the same way on Windows, macOS and Linux. Instead the query runs **in
ClickHouse** and the result is streamed back as Arrow record batches
(``FORMAT ArrowStream``), which the ETL runner registers in DuckDB and loads into the
lake without materializing the result in Python.

What the connector does around the user's query:

1. ``DESCRIBE (<query>)`` to learn the result columns and their ClickHouse types;
2. cursor pushdown — ``SELECT * FROM (<query>) WHERE `col` > <literal>`` with a literal
   that matches the column type (see :func:`platybus_clickhouse.query.cursor_literal`);
3. an outer projection that ``CAST``s the types ClickHouse cannot export to Arrow or
   exports in a shape DuckDB misreads (see :mod:`platybus_clickhouse.types`).

A connection cannot be queried as a DuckDB catalog (``select * from ch.db.table``):
:meth:`ClickHouseConnector.attach` explains that an extract is needed.
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import re
from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

import duckdb
import pyarrow as pa

from platybus.connectors.base import (
    BaseConnector,
    ConnectionCheck,
    ConnectorDependencyError,
    ParsedUrl,
    ReadRequest,
    Strategy,
)
from platybus.connectors.common import driver_error, filter_prefix, run_check
from platybus.errors import ConfigError, ConnectorError, PlatybusError
from platybus_clickhouse.query import Column, base_query, quote_string, read_query

SECURE_SCHEMES = frozenset({"clickhouses", "clickhouse+https"})
DEFAULT_PORT = 8123
DEFAULT_SECURE_PORT = 8443
DEFAULT_DATABASE = "default"
DEFAULT_USER = "default"
DEFAULT_CONNECT_TIMEOUT = 10
DEFAULT_SEND_RECEIVE_TIMEOUT = 300
#: Timeouts (seconds) used by :meth:`ClickHouseConnector.test`, whatever the URL says.
TEST_CONNECT_TIMEOUT = 5
TEST_SEND_RECEIVE_TIMEOUT = 15
#: Ports of the native TCP protocol, which this connector does not speak.
NATIVE_PORTS = frozenset({9000, 9440})
#: Databases hidden from :meth:`ClickHouseConnector.list_objects`.
SYSTEM_DATABASES = ("system", "INFORMATION_SCHEMA", "information_schema")
MAX_OBJECTS = 10_000
COMPRESSION = frozenset({"lz4", "zstd", "gzip", "br", "deflate"})
#: URL query options (everything else is rejected).
OPTIONS = frozenset(
    {
        "secure",
        "verify",
        "ca_cert",
        "client_cert",
        "client_cert_key",
        "server_host_name",
        "connect_timeout",
        "send_receive_timeout",
        "compress",
    }
)
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})
_SETTING_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_driver() -> Any:
    """Import ``clickhouse_connect`` lazily (it is an optional dependency of the core)."""
    try:
        return importlib.import_module("clickhouse_connect")
    except ImportError:
        raise ConnectorDependencyError(
            "clickhouse", "clickhouse-connect", extra="clickhouse"
        ) from None


def _flag(url: ParsedUrl, key: str, default: bool) -> bool:
    raw = url.option(key)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{url.scheme}://: option {key} must be true or false, got {raw!r}")


def _seconds(url: ParsedUrl, key: str, default: int) -> int:
    raw = url.option(key)
    if raw is None:
        return default
    if not raw.isdigit() or int(raw) <= 0:
        raise ConfigError(
            f"{url.scheme}://: option {key} must be a positive number of seconds, got {raw!r}"
        )
    return int(raw)


def _compression(url: ParsedUrl) -> bool | str:
    raw = url.option("compress")
    if raw is None:
        return True
    value = raw.strip().lower()
    if value in COMPRESSION:
        return value
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(
        f"{url.scheme}://: option compress must be true, false or one of "
        f"{', '.join(sorted(COMPRESSION))}; got {raw!r}"
    )


class _ArrowBatches:
    """Iterator over a ClickHouse Arrow stream that closes the HTTP response and client."""

    def __init__(self, connector: ClickHouseConnector, client: Any, stream: Any) -> None:
        self._connector = connector
        self._client = client
        self._stream = stream
        self._reader: Any = stream.gen
        self.schema: pa.Schema = self._reader.schema

    def __iter__(self) -> Iterator[pa.RecordBatch]:
        return self

    def __next__(self) -> pa.RecordBatch:
        if self._reader is None:
            raise StopIteration
        try:
            batch: pa.RecordBatch = self._reader.read_next_batch()
        except StopIteration:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise driver_error(self._connector.url, "reading the result", exc) from None
        return batch

    def close(self) -> None:
        if self._reader is None:
            return
        self._reader = None
        with contextlib.suppress(Exception):
            self._stream.source.close()
        _close(self._client)

    def __del__(self) -> None:  # the reader was dropped before it was exhausted
        self.close()


def _close(client: Any) -> None:
    with contextlib.suppress(Exception):
        client.close()


class ClickHouseConnector(BaseConnector):
    """Run queries in ClickHouse over HTTP(S) and stream the results as Arrow."""

    scheme: ClassVar[tuple[str, ...]] = (
        "clickhouse",
        "clickhouses",
        "clickhouse+http",
        "clickhouse+https",
    )
    strategy: ClassVar[Strategy] = "read"
    #: Not a real catalog: set so that the engine calls :meth:`attach` when SQL refers to
    #: the connection as ``<name>.<db>.<table>``, which turns DuckDB's generic "catalog
    #: does not exist" into an actionable error.
    attaches_catalog: ClassVar[bool] = True

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        url.require_known_options(set(OPTIONS))
        if not url.host:
            raise ConfigError(f"{url.masked}: host is missing (clickhouse://host:8123/database)")
        if "/" in url.path.strip("/"):
            raise ConfigError(f"{url.masked}: expected a single database name in the path")
        by_scheme = url.scheme in SECURE_SCHEMES
        self.secure = _flag(url, "secure", by_scheme)
        if by_scheme and not self.secure:
            raise ConfigError(
                f"{url.scheme}:// is always TLS; remove secure={url.option('secure')}"
            )
        self.verify = _flag(url, "verify", True)
        self.connect_timeout = _seconds(url, "connect_timeout", DEFAULT_CONNECT_TIMEOUT)
        self.send_receive_timeout = _seconds(
            url, "send_receive_timeout", DEFAULT_SEND_RECEIVE_TIMEOUT
        )
        self.compress = _compression(url)

    # -- URL parts ----------------------------------------------------------------
    @property
    def host(self) -> str:
        return self.url.host or ""

    @property
    def port(self) -> int:
        return self.url.port or (DEFAULT_SECURE_PORT if self.secure else DEFAULT_PORT)

    @property
    def database(self) -> str:
        return self.url.path.strip("/") or DEFAULT_DATABASE

    @property
    def username(self) -> str:
        return self.url.username or DEFAULT_USER

    def client_options(self) -> dict[str, Any]:
        """Keyword arguments for ``clickhouse_connect.get_client`` (contains the password)."""
        options: dict[str, Any] = {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "password": self.url.password or "",
            "database": self.database,
            "secure": self.secure,
            "verify": self.verify,
            "connect_timeout": self.connect_timeout,
            "send_receive_timeout": self.send_receive_timeout,
            "compress": self.compress,
            "client_name": "platybus",
        }
        for key in ("ca_cert", "client_cert", "client_cert_key", "server_host_name"):
            value = self.url.option(key)
            if value:
                options[key] = value
        return options

    # -- driver -------------------------------------------------------------------
    def _connect(self, **overrides: Any) -> Any:
        """A new driver client (the caller closes it)."""
        driver = load_driver()
        try:
            return driver.get_client(**{**self.client_options(), **overrides})
        except Exception as exc:
            raise self._error("connect", exc) from None

    def _error(self, action: str, exc: BaseException) -> ConnectorError:
        error = driver_error(self.url, action, exc)
        if self.port in NATIVE_PORTS:
            error = ConnectorError(
                f"{error.message} (port {self.port} is the native protocol; this connector uses "
                f"the HTTP interface, usually {DEFAULT_PORT} or {DEFAULT_SECURE_PORT} with TLS)"
            )
        return error

    def _rows(self, client: Any, sql: str, action: str) -> list[tuple[Any, ...]]:
        try:
            return [tuple(row) for row in client.query(sql).result_rows]
        except PlatybusError:
            raise
        except Exception as exc:
            raise self._error(action, exc) from None

    def describe(self, client: Any, query: str) -> list[Column]:
        """Result columns (name, ClickHouse type) of a SELECT."""
        rows = self._rows(client, f"DESCRIBE ({query})", "describing the source query")
        return [Column(str(row[0]), str(row[1])) for row in rows]

    # -- Connector ----------------------------------------------------------------
    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        details: dict[str, str] = {}

        def probe() -> str:
            client = self._connect(
                connect_timeout=min(self.connect_timeout, TEST_CONNECT_TIMEOUT),
                send_receive_timeout=min(self.send_receive_timeout, TEST_SEND_RECEIVE_TIMEOUT),
            )
            try:
                rows = self._rows(client, "SELECT version(), currentDatabase()", "probe")
            finally:
                _close(client)
            version, database = (str(v) for v in rows[0])
            details.update(
                version=version,
                database=database,
                user=self.username,
                endpoint=f"{'https' if self.secure else 'http'}://{self.host}:{self.port}",
            )
            return f"connected: ClickHouse {version}"

        check = run_check(self.url, probe)
        return dataclasses.replace(check, details=details) if check.ok else check

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        """ClickHouse is not attached to DuckDB: explain how to query it instead.

        The engine calls this when SQL mentions the connection name as a catalog or
        schema. When a schema with that name already exists the reference is the user's
        own table, so nothing is raised.
        """
        row = con.execute(
            "SELECT count(*) FROM duckdb_schemas() WHERE schema_name = ?", [self.name]
        ).fetchone()
        if row and row[0]:
            return
        raise ConnectorError(
            f"connection '{self.name}' is a ClickHouse source and cannot be queried as "
            f"{self.name}.<database>.<table>: ClickHouse is not attached to DuckDB. Load the "
            f"data with a pipeline extract (from: {self.name}, table: or query:) and query "
            f"the lake table; GET /api/connections/{self.name}/objects (the Connections page) "
            "lists the source tables."
        )

    def source_sql(self, request: ReadRequest) -> str:
        raise ConnectorError(
            "clickhouse:// is a read-strategy connector: there is no DuckDB SELECT for it, "
            "use read() (pipeline extracts do)"
        )

    def remote_sql(self, client: Any, request: ReadRequest) -> str:
        """The ClickHouse statement for ``request`` (cursor pushed down, Arrow-safe types)."""
        columns = self.describe(client, base_query(request, self.database))
        return read_query(request, columns, self.database)

    def read(self, con: duckdb.DuckDBPyConnection, request: ReadRequest) -> pa.RecordBatchReader:
        """Stream the requested rows; the query runs in ClickHouse.

        ``request.options`` are sent as ClickHouse query settings
        (``max_execution_time``, ``max_threads``, ...).
        """
        base_query(request, self.database)  # validate the request before connecting
        settings = _settings(request.options)
        client = self._connect()
        try:
            sql = self.remote_sql(client, request)
            try:
                stream = client.query_arrow_stream(sql, settings=settings or None)
                batches = _ArrowBatches(self, client, stream)
            except PlatybusError:
                raise
            except Exception as exc:
                raise self._error("query", exc) from None
        except BaseException:
            _close(client)
            raise
        return pa.RecordBatchReader.from_batches(batches.schema, batches)

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        """``database.table`` names (tables and views) visible to the user."""
        hidden = [d for d in SYSTEM_DATABASES if d != self.database]
        where = f"database NOT IN ({', '.join(quote_string(d) for d in hidden)})"
        if prefix:
            where += f" AND startsWith(concat(database, '.', name), {quote_string(prefix)})"
        sql = (
            "SELECT concat(database, '.', name) FROM system.tables "
            f"WHERE {where} AND NOT is_temporary ORDER BY 1 LIMIT {MAX_OBJECTS}"
        )
        client = self._connect()
        try:
            rows = self._rows(client, sql, "listing tables")
        finally:
            _close(client)
        return filter_prefix((str(row[0]) for row in rows), prefix, MAX_OBJECTS)


def _settings(options: Mapping[str, Any]) -> dict[str, Any]:
    """Validate extract ``options`` used as ClickHouse query settings."""
    settings: dict[str, Any] = {}
    for key, value in options.items():
        if not _SETTING_NAME.match(str(key)):
            raise ConfigError(f"invalid ClickHouse setting name {key!r}")
        if isinstance(value, bool):
            settings[key] = 1 if value else 0
        elif isinstance(value, int | float | str):
            settings[key] = value
        else:
            raise ConfigError(f"unsupported value for ClickHouse setting {key}: {value!r}")
    return settings
