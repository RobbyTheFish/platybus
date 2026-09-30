"""Helpers shared by the built-in connectors: checks, literals, file readers, local paths."""

from __future__ import annotations

import contextlib
import math
import re
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from datetime import time as dtime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import duckdb

from platybus.catalog.ducklake import load_extension
from platybus.config.secrets import redact
from platybus.connectors.base import ConnectionCheck, CursorFilter, ParsedUrl
from platybus.errors import ConfigError, ConnectorError
from platybus.sqlutil import quote_ident, quote_literal

Dialect = Literal["duckdb", "postgres", "mysql"]

#: File formats understood by the file/object-store readers.
FORMATS = ("csv", "parquet", "json")

_READERS = {"csv": "read_csv_auto", "parquet": "read_parquet", "json": "read_json_auto"}
_EXTENSIONS = {
    ".csv": "csv",
    ".tsv": "csv",
    ".txt": "csv",
    ".parquet": "parquet",
    ".pq": "parquet",
    ".json": "json",
    ".jsonl": "json",
    ".ndjson": "json",
}
_COMPRESSION = (".gz", ".zst", ".gzip", ".zstd")
_OPTION_KEY = re.compile(r"^[a-z_][a-z0-9_]*$")


def ensure_extension(con: duckdb.DuckDBPyConnection, name: str) -> None:
    """INSTALL/LOAD a DuckDB extension, reporting failures as :class:`ConnectorError`."""
    try:
        load_extension(con, name)
    except Exception as exc:
        raise ConnectorError(str(exc)) from None


def run_check(url: ParsedUrl, probe: Callable[[], str]) -> ConnectionCheck:
    """Run ``probe`` and turn the outcome into a :class:`ConnectionCheck` (never raises).

    ``probe`` returns a short success message; any exception becomes ``ok=False`` with a
    redacted message.
    """
    started = time.perf_counter()
    try:
        message = probe()
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000
        text = redact(str(exc), url.secrets()) or type(exc).__name__
        return ConnectionCheck(ok=False, message=text, latency_ms=round(elapsed, 1))
    elapsed = (time.perf_counter() - started) * 1000
    return ConnectionCheck(ok=True, message=message, latency_ms=round(elapsed, 1))


def driver_error(url: ParsedUrl, action: str, exc: BaseException) -> ConnectorError:
    """A :class:`ConnectorError` for a failed driver call, with secrets redacted."""
    return ConnectorError(f"{action} failed for {url.masked}: {redact(str(exc), url.secrets())}")


def sql_literal(value: Any, dialect: Dialect = "duckdb") -> str:
    """Render a Python value as a SQL literal for cursor filters.

    Timezone-aware datetimes are converted to naive UTC (source systems disagree on
    offset syntax).
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ConfigError(f"cursor value {value!r} is not a finite number")
        return repr(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ConfigError(f"cursor value {value!r} is not a finite number")
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        text = value.isoformat(sep=" ")
    elif isinstance(value, date | dtime):
        text = value.isoformat()
    elif isinstance(value, str):
        text = value
    else:
        raise ConfigError(f"unsupported cursor value type {type(value).__name__}")
    if dialect == "mysql":
        text = text.replace("\\", "\\\\")
    return quote_literal(text)


def quote_ident_for(name: str, dialect: Dialect) -> str:
    """Quote an identifier in the source dialect (MySQL uses backticks)."""
    if dialect == "mysql":
        if not name or "\x00" in name:
            raise ValueError("invalid SQL identifier")
        return "`" + name.replace("`", "``") + "`"
    return quote_ident(name)


def cursor_predicate(cursor: CursorFilter | None, dialect: Dialect = "duckdb") -> str | None:
    """``"col" > <literal>`` for an incremental filter, or ``None`` (full read)."""
    if cursor is None or cursor.value is None:
        return None
    return f"{quote_ident_for(cursor.column, dialect)} > {sql_literal(cursor.value, dialect)}"


def wrap_with_filter(select: str, cursor: CursorFilter | None, dialect: Dialect) -> str:
    """Wrap a SELECT so the cursor filter is applied on top of it."""
    query = strip_statement(select)
    predicate = cursor_predicate(cursor, dialect)
    if predicate is None:
        return query
    return f"select * from ({query}) as platybus_src where {predicate}"


def strip_statement(sql: str) -> str:
    """Trim whitespace and trailing semicolons from a single statement."""
    query = sql.strip()
    while query.endswith(";"):
        query = query[:-1].rstrip()
    if not query:
        raise ConfigError("empty source query")
    return query


def infer_format(path: str, explicit: str | None = None) -> str:
    """``csv`` | ``parquet`` | ``json`` from an explicit value or the file extension."""
    if explicit:
        fmt = explicit.lower()
        if fmt in ("jsonl", "ndjson"):
            fmt = "json"
        if fmt == "tsv":
            fmt = "csv"
        if fmt not in FORMATS:
            raise ConfigError(f"unsupported format {explicit!r} (expected csv, parquet or json)")
        return fmt
    name = path.rsplit("/", 1)[-1].split("?", 1)[0].lower()
    for comp in _COMPRESSION:
        if name.endswith(comp):
            name = name[: -len(comp)]
            break
    for ext, fmt in _EXTENSIONS.items():
        if name.endswith(ext):
            return fmt
    raise ConfigError(f"cannot infer the file format of {path!r}; set format: csv | parquet | json")


def _option_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float | Decimal):
        return str(value)
    if isinstance(value, str):
        return quote_literal(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_option_value(v) for v in value) + "]"
    raise ConfigError(f"unsupported reader option value {value!r}")


def reader_sql(location: str, fmt: str, options: Mapping[str, Any] | None = None) -> str:
    """``read_parquet('<location>', opt := value, ...)`` for a file or glob."""
    args = [quote_literal(location)]
    for key, value in (options or {}).items():
        if not _OPTION_KEY.match(key):
            raise ConfigError(f"invalid reader option name {key!r}")
        args.append(f"{key} = {_option_value(value)}")
    return f"{_READERS[fmt]}({', '.join(args)})"


def select_from_reader(
    location: str,
    fmt: str,
    cursor: CursorFilter | None,
    options: Mapping[str, Any] | None = None,
) -> str:
    sql = f"select * from {reader_sql(location, fmt, options)}"
    predicate = cursor_predicate(cursor)
    return f"{sql} where {predicate}" if predicate else sql


def join_location(base: str, path: str | None) -> str:
    """Join an object-store/file base URL and a relative path (``/`` separators)."""
    if not path:
        return base
    rel = path.replace("\\", "/").lstrip("/")
    return f"{base.rstrip('/')}/{rel}"


def filter_prefix(keys: Iterable[str], prefix: str, limit: int = 10_000) -> list[str]:
    norm = prefix.replace("\\", "/").lstrip("/")
    result = sorted(k for k in keys if k.startswith(norm))
    return result[:limit]


# ---------------------------------------------------------------------- local paths
def _windows_drive(path: str) -> str:
    """``/C:/dir`` → ``C:/dir``."""
    if len(path) >= 3 and path[0] == "/" and path[2] == ":" and path[1].isalpha():
        return path[1:]
    return path


def file_url_path(raw: str) -> str:
    """Filesystem path of a ``file://`` URL (without query string).

    ``file:///abs/dir`` → ``/abs/dir``; ``file:///C:/data`` → ``C:/data``;
    ``file://./rel`` or ``file://rel/dir`` → relative ``./rel`` / ``rel/dir``.
    """
    parts = urlsplit(raw)
    path = unquote(parts.path)
    netloc = unquote(parts.netloc)
    if netloc in ("", "localhost"):
        return _windows_drive(path) or "/"
    if len(netloc) == 2 and netloc[1] == ":" and netloc[0].isalpha():  # file://C:/data
        return netloc + (path or "/")
    return netloc + path  # relative: file://./data, file://data/x


def sqlite_url_path(raw: str) -> str:
    """Filesystem path of a ``sqlite:`` URL (SQLAlchemy convention, no query string).

    ``sqlite:///rel.db`` → ``rel.db``; ``sqlite:////abs.db`` → ``/abs.db``;
    ``sqlite:///C:/x.db`` → ``C:/x.db``.
    """
    body = raw.split(":", 1)[1].split("?", 1)[0]
    path = unquote(body)
    if path.startswith("///"):
        path = path[3:]
    elif path.startswith("//"):
        path = path[2:]
    return path


def is_absolute_path(path: str) -> bool:
    if path.startswith(("/", "\\\\")):
        return True
    return bool(re.match(r"^[A-Za-z]:[/\\]", path))


def absolutize_local_url(url: str, root: Path) -> str:
    """Make relative ``file://`` / ``sqlite:`` URLs absolute against ``root``.

    Connectors resolve remaining relative paths against the current directory; the
    registry calls this with the project root so paths in ``connections.yml`` are
    project-relative regardless of where the CLI was started.
    """
    scheme = url.split(":", 1)[0].lower()
    if scheme == "file":
        path = file_url_path(url)
        if is_absolute_path(path):
            return url
        query = urlsplit(url).query
        abs_path = (root / path).resolve().as_posix()
        prefix = "file:///" if not abs_path.startswith("/") else "file://"
        return prefix + abs_path + (f"?{query}" if query else "")
    if scheme == "sqlite":
        path = sqlite_url_path(url)
        if not path or path == ":memory:" or is_absolute_path(path):
            return url
        query = url.split("?", 1)[1] if "?" in url else ""
        abs_path = (root / path).resolve().as_posix()
        return "sqlite:///" + abs_path + (f"?{query}" if query else "")
    return url


def local_path(path: str) -> Path:
    """A local path, relative ones resolved against the current directory."""
    p = Path(path)
    return p if p.is_absolute() else (Path.cwd() / p)


def detach_quietly(con: duckdb.DuckDBPyConnection, alias: str) -> None:
    with contextlib.suppress(duckdb.Error):
        con.execute(f"DETACH DATABASE IF EXISTS {quote_ident(alias)}")


def drop_secret_quietly(con: duckdb.DuckDBPyConnection, name: str) -> None:
    with contextlib.suppress(duckdb.Error):
        con.execute(f"DROP SECRET IF EXISTS {quote_ident(name)}")


def is_attached(con: duckdb.DuckDBPyConnection, alias: str) -> bool:
    row = con.execute(
        "SELECT count(*) FROM duckdb_databases() WHERE database_name = ?", [alias]
    ).fetchone()
    return bool(row and row[0])


def list_catalog_tables(con: duckdb.DuckDBPyConnection, alias: str, prefix: str = "") -> list[str]:
    """``schema.table`` names (tables and views) of an attached database."""
    rows = con.execute(
        "SELECT schema_name || '.' || table_name FROM duckdb_tables() WHERE database_name = ? "
        "UNION ALL "
        "SELECT schema_name || '.' || view_name FROM duckdb_views() "
        "WHERE database_name = ? AND NOT internal "
        "ORDER BY 1",
        [alias, alias],
    ).fetchall()
    return filter_prefix((str(r[0]) for r in rows), prefix)
