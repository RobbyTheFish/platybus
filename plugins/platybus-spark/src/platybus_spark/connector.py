"""Apache Spark connector (strategy *read*, Spark Connect).

URL — the Spark Connect connection string, with options after ``;`` or in the query::

    sc://spark-connect.internal:15002/;use_ssl=true;token=${SPARK_TOKEN}
    sc://spark-connect.internal:15002?catalog=spark_catalog&database=sales

Why *read*: DuckDB cannot attach a Spark cluster. The query runs **in Spark** and the
result comes back over gRPC as Arrow record batches, which the ETL runner loads into the
target store batch by batch, so memory stays bounded whatever the result size. The client
is ``pyspark-client``: no JVM on the Platybus side.

Around the user's query the connector:

1. resolves the result schema without running it (``DataFrame.schema`` is an analyze
   call on the server);
2. pushes the incremental cursor down as ``WHERE col > CAST(:platybus_cursor AS type)``
   with the watermark bound as a parameter;
3. converts the types Arrow / DuckDB cannot take as they are (``VARIANT`` → JSON text,
   intervals → strings; see :mod:`platybus_spark.types`).

The session runs with ``spark.sql.session.timeZone = UTC``. A connection cannot be
queried as a DuckDB catalog: :meth:`SparkConnector.attach` says to load it first.
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import re
import warnings
from collections.abc import Iterator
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
from platybus_spark.query import (
    Column,
    base_query,
    columns_from_schema,
    quote_ident,
    read_query,
)

DEFAULT_PORT = 15002
#: Options understood by the Spark Connect client itself (sent in the channel string).
CHANNEL_OPTIONS = ("use_ssl", "token", "user_id")
#: Options of this connector.
OPTIONS = frozenset({*CHANNEL_OPTIONS, "catalog", "database"})
SESSION_CONF_PREFIX = "session_conf."
_CONF_NAME = re.compile(r"^spark\.[A-Za-z0-9_.\-]+$")
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})
MAX_OBJECTS = 10_000
#: The standalone master port: a common mix-up with the Connect server address.
MASTER_PORT = 7077


def load_session_class() -> Any:
    """``pyspark.sql.connect.session.SparkSession`` (``pyspark-client`` is optional)."""
    try:
        with warnings.catch_warnings():
            # pyspark warns about pandas versions on import; Platybus does not use pandas
            warnings.simplefilter("ignore", FutureWarning)
            module = importlib.import_module("pyspark.sql.connect.session")
    except ImportError:
        raise ConnectorDependencyError("sc", "pyspark-client", extra="spark") from None
    return module.SparkSession


def _split_options(url: ParsedUrl) -> tuple[str, dict[str, str]]:
    """The path without ``;key=value`` parameters, and all options (path + query)."""
    path, _, tail = url.path.partition(";")
    options: dict[str, str] = {}
    for part in tail.split(";"):
        if not part.strip():
            continue
        key, sep, value = part.partition("=")
        if not sep:
            raise ConfigError(f"{url.masked}: expected key=value, got {key.strip()!r}")
        options[key.strip()] = value.strip()
    for key, value in url.params.items():
        if key in options and options[key] != value:
            raise ConfigError(f"{url.masked}: option {key} is set twice")
        options[key] = value
    return path, options


def _flag(url: ParsedUrl, key: str) -> bool | None:
    raw = url.option(key)
    if raw is None:
        return None
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"sc://: option {key} must be true or false, got {raw!r}")


class _Batches:
    """Arrow batches of one query; closes the Spark session when done or dropped."""

    def __init__(
        self,
        connector: SparkConnector,
        session: Any,
        schema: pa.Schema,
        tables: Iterator[Any],
    ) -> None:
        self._connector = connector
        self._session: Any = session
        self.schema = schema
        self._tables = tables
        self._pending: list[pa.RecordBatch] = []

    def __iter__(self) -> Iterator[pa.RecordBatch]:
        return self

    def __next__(self) -> pa.RecordBatch:
        while not self._pending:
            if self._session is None:
                raise StopIteration
            try:
                item = next(self._tables)
            except StopIteration:
                self.close()
                raise
            except Exception as exc:
                self.close()
                raise self._connector.error("reading the result", exc) from None
            if isinstance(item, pa.Table):
                table = item.cast(self.schema) if item.schema != self.schema else item
                self._pending.extend(table.to_batches())
        return self._pending.pop(0)

    def close(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            _stop(session)

    def __del__(self) -> None:  # dropped before it was exhausted
        self.close()


def _stop(session: Any) -> None:
    with contextlib.suppress(Exception):
        session.stop()


class SparkConnector(BaseConnector):
    """Run Spark SQL through Spark Connect and stream the results as Arrow."""

    scheme: ClassVar[tuple[str, ...]] = ("sc", "spark")
    strategy: ClassVar[Strategy] = "read"
    #: Not a real catalog: lets the engine call :meth:`attach` when SQL refers to the
    #: connection as a catalog, to explain that the data must be loaded first.
    attaches_catalog: ClassVar[bool] = True

    def __init__(self, name: str, url: ParsedUrl) -> None:
        if url.scheme == "spark":
            raise ConfigError(
                f"{url.masked} looks like a Spark master URL; Platybus talks to a Spark "
                f"Connect server: use sc://<host>:{DEFAULT_PORT} (start it with "
                "sbin/start-connect-server.sh)"
            )
        path, options = _split_options(url)
        if path.strip("/"):
            raise ConfigError(
                f"{url.masked}: sc:// URLs have no path; set the database with ?database=<name>"
            )
        # keep every option in params, so masking, redaction and option checks see them
        url = dataclasses.replace(url, path="", params=options)
        super().__init__(name, url)
        conf = {k for k in options if k.startswith(SESSION_CONF_PREFIX)}
        url.require_known_options(set(OPTIONS) | conf)
        self.session_conf: dict[str, str] = {}
        for key in sorted(conf):
            conf_name = key[len(SESSION_CONF_PREFIX) :]
            if not _CONF_NAME.match(conf_name):
                raise ConfigError(f"sc://: invalid Spark conf name {conf_name!r} in {key}")
            self.session_conf[conf_name] = options[key]
        if not url.host:
            raise ConfigError(f"{url.masked}: host is missing (sc://host:{DEFAULT_PORT})")
        if url.port == MASTER_PORT:
            raise ConfigError(
                f"{url.masked}: port {MASTER_PORT} is the Spark master; the Spark Connect "
                f"server listens on {DEFAULT_PORT} by default"
            )
        # like the Spark Connect client: a token implies TLS (except to localhost)
        self.use_ssl = bool(_flag(url, "use_ssl")) or (
            bool(url.option("token")) and self.url.host != "localhost"
        )
        self.catalog = url.option("catalog") or None
        self.database = url.option("database") or None

    # -- URL parts ----------------------------------------------------------------
    @property
    def host(self) -> str:
        return self.url.host or ""

    @property
    def port(self) -> int:
        return self.url.port or DEFAULT_PORT

    def channel_url(self) -> str:
        """The connection string for the Spark Connect client (contains the token)."""
        params = ["user_agent=platybus"]
        if _flag(self.url, "use_ssl"):
            params.append("use_ssl=true")
        for key in ("token", "user_id"):
            value = self.url.option(key)
            if value:
                if ";" in value:
                    raise ConfigError(f"sc://: option {key} cannot contain ';'")
                params.append(f"{key}={value}")
        return f"sc://{self.host}:{self.port}/;{';'.join(params)}"

    # -- driver -------------------------------------------------------------------
    def error(self, action: str, exc: BaseException) -> ConnectorError:
        message = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        return driver_error(self.url, action, Exception(message))

    def _session(self) -> Any:
        """A new Spark Connect session (the caller stops it)."""
        session_class = load_session_class()
        try:
            session = session_class.builder.remote(self.channel_url()).create()
        except PlatybusError:
            raise
        except Exception as exc:
            raise self.error("connect", exc) from None
        try:
            session.conf.set("spark.sql.session.timeZone", "UTC")
            for key, value in self.session_conf.items():
                session.conf.set(key, value)
            if self.catalog:
                session.catalog.setCurrentCatalog(self.catalog)
            if self.database:
                session.catalog.setCurrentDatabase(self.database)
        except Exception as exc:
            _stop(session)
            raise self.error("configuring the session", exc) from None
        return session

    def describe(self, session: Any, sql: str) -> list[Column]:
        """Result columns of ``sql``, resolved by the server without running it."""
        try:
            schema = session.sql(sql).schema
        except Exception as exc:
            raise self.error("describing the source query", exc) from None
        return columns_from_schema(schema.jsonValue())

    def _rows(self, session: Any, sql: str, action: str) -> list[Any]:
        try:
            return list(session.sql(sql).collect())
        except Exception as exc:
            raise self.error(action, exc) from None

    # -- Connector ----------------------------------------------------------------
    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        details: dict[str, str] = {}

        def probe() -> str:
            session = self._session()
            try:
                version = str(session.version)
                catalog = str(session.catalog.currentCatalog())
                database = str(session.catalog.currentDatabase())
            except PlatybusError:
                raise
            except Exception as exc:
                raise self.error("probe", exc) from None
            finally:
                _stop(session)
            details.update(
                version=version,
                catalog=catalog,
                database=database,
                endpoint=f"sc://{self.host}:{self.port}",
                tls="yes" if self.use_ssl else "no",
            )
            return f"connected: Spark {version}"

        check = run_check(self.url, probe)
        return dataclasses.replace(check, details=details) if check.ok else check

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        """Spark is not attached to DuckDB: explain how to query it instead.

        Called by the engine when SQL mentions the connection name as a catalog or
        schema; a user schema with that name is left alone.
        """
        row = con.execute(
            "SELECT count(*) FROM duckdb_schemas() WHERE schema_name = ?", [self.name]
        ).fetchone()
        if row and row[0]:
            return
        raise ConnectorError(
            f"connection '{self.name}' is a Spark source and cannot be queried as "
            f"{self.name}.<database>.<table>: Spark is not attached to DuckDB. Load the data "
            f"with an ingestion job (from: {self.name}, table: or query:) and query the "
            f"lake table; GET /api/connections/{self.name}/objects (the Sources page) lists "
            "the source tables."
        )

    def source_sql(self, request: ReadRequest) -> str:
        raise ConnectorError(
            "sc:// is a read-strategy connector: there is no DuckDB SELECT for it, use "
            "read() (pipeline extracts do)"
        )

    def remote_sql(self, session: Any, request: ReadRequest) -> tuple[str, dict[str, str]]:
        """The Spark statement for ``request`` and its parameters."""
        columns = self.describe(session, base_query(request))
        return read_query(request, columns)

    def read(self, con: duckdb.DuckDBPyConnection, request: ReadRequest) -> pa.RecordBatchReader:
        """Stream the requested rows; the query runs in Spark.

        ``request.options`` are set as Spark SQL confs for the session
        (``spark.sql.shuffle.partitions``, ...).
        """
        base_query(request)  # validate the request before connecting
        confs = _confs(request.options)
        session = self._session()
        try:
            for key, value in confs.items():
                session.conf.set(key, value)
            sql, args = self.remote_sql(session, request)
            try:
                frame = session.sql(sql, args=args) if args else session.sql(sql)
                schema = _arrow_schema(frame.schema)
                tables = _arrow_tables(session, frame)
            except PlatybusError:
                raise
            except Exception as exc:
                raise self.error("query", exc) from None
            batches = _Batches(self, session, schema, tables)
        except BaseException:
            _stop(session)
            raise
        return pa.RecordBatchReader.from_batches(batches.schema, batches)

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        """``database.table`` names (tables and views) of the current catalog."""
        names: list[str] = []
        session = self._session()
        try:
            databases = [str(r[0]) for r in self._rows(session, "SHOW DATABASES", "listing")]
            for database in sorted(databases):
                if prefix and not (
                    f"{database}.".startswith(prefix) or prefix.startswith(f"{database}.")
                ):
                    continue
                rows = self._rows(
                    session, f"SHOW TABLES IN {quote_ident(database)}", "listing tables"
                )
                for row in rows:
                    values = row.asDict() if hasattr(row, "asDict") else dict(enumerate(row))
                    if values.get("isTemporary", False):
                        continue
                    table = values.get("tableName", values.get(1))
                    names.append(f"{database}.{table}")
                if len(names) >= MAX_OBJECTS:
                    break
        finally:
            _stop(session)
        return filter_prefix(names, prefix, MAX_OBJECTS)


def _arrow_schema(spark_schema: Any) -> pa.Schema:
    """The Arrow schema of a Spark result, timestamps in UTC."""
    types = importlib.import_module("pyspark.sql.pandas.types")
    schema: pa.Schema = types.to_arrow_schema(spark_schema, timezone="UTC")
    return schema


def _arrow_tables(session: Any, frame: Any) -> Iterator[Any]:
    """The result as a stream of Arrow tables (one per batch the server sends).

    Uses the client's streaming fetch, which ``DataFrame.toLocalIterator`` is built on,
    so memory is bounded by one batch; falls back to ``toArrow()`` if a client version
    does not have it.
    """
    client = getattr(session, "client", None)
    plan = getattr(frame, "_plan", None)
    if client is not None and plan is not None and hasattr(client, "to_table_as_iterator"):
        return iter(client.to_table_as_iterator(plan.to_proto(client), plan.observations))
    return iter([frame.toArrow()])


def _confs(options: Any) -> dict[str, str]:
    """Validate extract ``options`` used as Spark SQL confs."""
    confs: dict[str, str] = {}
    for key, value in dict(options).items():
        if not _CONF_NAME.match(str(key)):
            raise ConfigError(f"invalid Spark conf name {key!r} (expected spark.*)")
        if isinstance(value, bool):
            confs[key] = "true" if value else "false"
        elif isinstance(value, int | float | str):
            confs[key] = str(value)
        else:
            raise ConfigError(f"unsupported value for Spark conf {key}: {value!r}")
    return confs
