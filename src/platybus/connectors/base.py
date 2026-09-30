"""Connector contract: URL scheme → class that exposes an external system to DuckDB.

Strategies (see the ``add-connector`` skill):

- *attach* — DuckDB reaches the system natively (``ATTACH``, ``CREATE SECRET``, httpfs).
  :meth:`Connector.source_sql` returns a SELECT that runs inside DuckDB (pushdown).
- *read* — a Python client streams Arrow batches; :meth:`Connector.read` is the source.

Connectors never open their own DuckDB connections: the engine passes one in.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, Protocol, runtime_checkable
from urllib.parse import parse_qsl, unquote, urlsplit

import duckdb
import pyarrow as pa

from platybus.config.secrets import mask
from platybus.errors import ConfigError, ConnectorError

Strategy = Literal["attach", "read"]


class ConnectorDependencyError(ConnectorError):
    """An optional Python dependency needed by a connector is not installed."""

    code = "connector_dependency_missing"
    status_code = 501
    exit_code = 1

    def __init__(self, scheme: str, package: str, extra: str | None = None) -> None:
        hint = f"pip install 'platybus[{extra}]'" if extra else f"pip install {package}"
        super().__init__(f"the {scheme}:// connector needs '{package}' ({hint})")


@dataclass(frozen=True)
class ParsedUrl:
    """A resolved connection URL (``${ENV}`` already substituted).

    ``raw`` contains secrets: never log it — use :attr:`masked`.
    """

    raw: str
    scheme: str
    username: str | None
    password: str | None
    host: str | None
    port: int | None
    path: str
    params: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, url: str) -> ParsedUrl:
        if "://" not in url and not url.startswith("sqlite:"):
            raise ConfigError(f"invalid connection URL {mask(url)!r}: expected scheme://...")
        parts = urlsplit(url)
        try:
            port = parts.port
        except ValueError as exc:
            raise ConfigError(f"invalid port in URL {mask(url)!r}") from exc
        return cls(
            raw=url,
            scheme=parts.scheme.lower(),
            username=unquote(parts.username) if parts.username else None,
            password=unquote(parts.password) if parts.password else None,
            host=parts.hostname,
            port=port,
            path=unquote(parts.path),
            params=dict(parse_qsl(parts.query, keep_blank_values=True)),
        )

    @property
    def masked(self) -> str:
        return mask(self.raw)

    def secrets(self) -> list[str]:
        """Secret values inside the URL, for redacting driver error messages."""
        values = [self.password] if self.password else []
        values += [v for k, v in self.params.items() if k.lower() in _SECRET_PARAMS and v]
        return values

    def option(self, key: str, default: str | None = None) -> str | None:
        return self.params.get(key, default)

    def require_known_options(self, known: set[str]) -> None:
        unknown = set(self.params) - known
        if unknown:
            raise ConfigError(
                f"{self.scheme}:// does not support option(s): {', '.join(sorted(unknown))}"
            )


_SECRET_PARAMS = {"password", "secret", "token", "key", "session_token", "api_key", "sig"}


@dataclass(frozen=True)
class ConnectionCheck:
    """Result of :meth:`Connector.test`."""

    ok: bool
    message: str
    latency_ms: float = 0.0
    details: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CursorFilter:
    """Incremental extract filter: rows with ``column > value`` (``value`` None = all)."""

    column: str
    value: Any = None


@dataclass(frozen=True)
class ReadRequest:
    """What to read from a source.

    - databases: ``query`` in the *source* dialect (e.g. ``select * from public.orders``)
      or ``table`` (``schema.table``);
    - stores/files/http: ``path`` relative to the URL (globs allowed) and ``format``
      (``csv`` | ``parquet`` | ``json``; inferred from the extension when omitted).
    """

    query: str | None = None
    table: str | None = None
    path: str | None = None
    format: str | None = None
    cursor: CursorFilter | None = None
    options: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class Connector(Protocol):
    """An external system addressed by URL."""

    #: URL schemes handled, e.g. ``("postgres", "postgresql")``.
    scheme: ClassVar[tuple[str, ...]]
    strategy: ClassVar[Strategy]

    name: str
    url: ParsedUrl

    def __init__(self, name: str, url: ParsedUrl) -> None: ...

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        """Cheap reachability check (``select 1``, list one object)."""
        ...

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        """Make the source visible to DuckDB (ATTACH / CREATE SECRET). Idempotent."""
        ...

    def source_sql(self, request: ReadRequest) -> str:
        """A DuckDB SELECT producing the requested rows (valid after :meth:`attach`)."""
        ...

    def read(self, con: duckdb.DuckDBPyConnection, request: ReadRequest) -> pa.RecordBatchReader:
        """Stream the requested rows as Arrow batches."""
        ...

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        """Tables (``schema.table``) for databases, object keys for stores."""
        ...


class BaseConnector:
    """Convenience base: stores name/url, default :meth:`read` via :meth:`source_sql`."""

    scheme: ClassVar[tuple[str, ...]] = ()
    strategy: ClassVar[Strategy] = "attach"
    #: True when :meth:`attach` exposes the source as a DuckDB catalog named after the
    #: connection (``select * from <name>.schema.table``); used for lazy attachment.
    attaches_catalog: ClassVar[bool] = False

    def __init__(self, name: str, url: ParsedUrl) -> None:
        self.name = name
        self.url = url

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.name!r}, {self.url.masked!r})"

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        raise NotImplementedError

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        raise NotImplementedError

    def source_sql(self, request: ReadRequest) -> str:
        raise NotImplementedError

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        raise NotImplementedError

    def read(self, con: duckdb.DuckDBPyConnection, request: ReadRequest) -> pa.RecordBatchReader:
        self.attach(con)
        return con.execute(self.source_sql(request)).to_arrow_reader(batch_size=100_000)
