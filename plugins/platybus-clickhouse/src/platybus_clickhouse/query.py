"""ClickHouse SQL building: identifiers, literals, cursor pushdown, Arrow-safe projection."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from platybus.connectors.base import CursorFilter, ReadRequest
from platybus.connectors.common import strip_statement
from platybus.errors import ConfigError
from platybus.sqlutil import split_qualified
from platybus_clickhouse.types import arrow_safe_type, base_type

_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")
_TIMESTAMP = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})"
    r"(?:[ T](?P<hm>\d{2}:\d{2})(?::(?P<sec>\d{2}))?(?:\.(?P<frac>\d{1,9}))?)?"
    r"\s*(?P<tz>Z|z|[+-]\d{2}(?::?\d{2})?(?::?\d{2})?)?$"
)
_ZERO_OFFSET = re.compile(r"^[+-]00(:?00)?(:?00)?$")
_NUMERIC_PREFIXES = ("Int", "UInt", "Float")


@dataclass(frozen=True)
class Column:
    """A result column as reported by ``DESCRIBE``."""

    name: str
    type: str


def quote_ident(name: str) -> str:
    """Backtick-quote a ClickHouse identifier."""
    if not name or "\x00" in name:
        raise ConfigError(f"invalid ClickHouse identifier {name!r}")
    return "`" + name.replace("\\", "\\\\").replace("`", "\\`") + "`"


def quote_string(value: str) -> str:
    """A ClickHouse string literal (backslash escapes)."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'").replace("\x00", "\\0")
    return f"'{escaped}'"


def table_ref(table: str, default_database: str) -> str:
    """``db.table`` (or ``table`` in the default database) as a quoted reference."""
    try:
        database, name = split_qualified(table, default_schema=default_database)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    return f"{quote_ident(database)}.{quote_ident(name)}"


def base_query(request: ReadRequest, default_database: str) -> str:
    """The SELECT a request asks for, before cursor pushdown and type casts."""
    if request.query and request.table:
        raise ConfigError("set either query or table, not both")
    if request.path:
        raise ConfigError("clickhouse:// sources take query or table, not path")
    if request.query:
        return strip_statement(request.query)
    if request.table:
        return f"SELECT * FROM {table_ref(request.table, default_database)}"
    raise ConfigError("clickhouse:// source needs query or table")


# ---------------------------------------------------------------------- literals
def _text(value: Any) -> str:
    """Canonical text of a cursor value (watermarks are stored as text)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ConfigError(f"cursor value {value!r} is not a finite number")
        return repr(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ConfigError(f"cursor value {value!r} is not a finite number")
        return f"{value:f}"
    if isinstance(value, datetime):
        moment: datetime = value
        if moment.tzinfo is not None:
            moment = moment.astimezone(UTC).replace(tzinfo=None)
        return moment.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value
    raise ConfigError(f"unsupported cursor value type {type(value).__name__}")


def utc_timestamp(text: str) -> tuple[str, str, str]:
    """``(date, time, fraction)`` in UTC of a timestamp string; naive values are UTC.

    Accepts what DuckDB prints for ``DATE`` / ``TIMESTAMP`` / ``TIMESTAMPTZ`` values and
    ISO 8601 (``2024-01-03 10:00:00.5+03``, ``2024-01-03T07:00:00Z``).
    """
    match = _TIMESTAMP.match(text.strip())
    if match is None:
        raise ConfigError(f"cursor value {text!r} is not a date or timestamp")
    day = match["date"]
    clock = f"{match['hm'] or '00:00'}:{match['sec'] or '00'}"
    fraction = (match["frac"] or "").rstrip("0")
    offset = match["tz"]
    if offset and offset not in ("Z", "z") and not _ZERO_OFFSET.match(offset):
        try:
            moment = datetime.fromisoformat(f"{day}T{clock}{offset}").astimezone(UTC)
        except ValueError:
            raise ConfigError(f"cursor value {text!r} is not a valid timestamp") from None
        day, clock = moment.strftime("%Y-%m-%d"), moment.strftime("%H:%M:%S")
    return day, clock, fraction


def cursor_literal(value: Any, column_type: str) -> str:
    """Render a watermark as a ClickHouse literal comparable with a ``column_type`` column.

    Timestamps become ``toDateTime('…', 'UTC')`` / ``toDateTime64('…', scale, 'UTC')``
    (an instant, independent of the column or server time zone); numbers are rendered
    bare for integer/float columns; everything else is a quoted string, which ClickHouse
    converts to the column type (decimals, UUIDs, enums, dates).
    """
    text = _text(value)
    kind = base_type(column_type).name
    if kind in ("Date", "Date32"):
        return quote_string(utc_timestamp(text)[0])
    if kind in ("DateTime", "DateTime64"):
        day, clock, fraction = utc_timestamp(text)
        if fraction:
            return f"toDateTime64('{day} {clock}.{fraction}', {len(fraction)}, 'UTC')"
        if kind == "DateTime":
            return f"toDateTime('{day} {clock}', 'UTC')"
        return f"toDateTime64('{day} {clock}', 0, 'UTC')"
    if kind.startswith(_NUMERIC_PREFIXES) and _NUMBER.match(text):
        return text
    if kind == "Bool" and text.lower() in ("true", "false"):
        return text.lower()
    return quote_string(text)


# ---------------------------------------------------------------------- queries
def filtered_query(base: str, cursor: CursorFilter | None, columns: Sequence[Column]) -> str:
    """Wrap ``base`` so only rows with ``cursor.column > cursor.value`` are returned."""
    if cursor is None or cursor.value is None:
        return base
    types = {c.name: c.type for c in columns}
    if cursor.column not in types:
        known = ", ".join(types) or "none"
        raise ConfigError(f"cursor column {cursor.column!r} is not in the source columns ({known})")
    literal = cursor_literal(cursor.value, types[cursor.column])
    return f"SELECT * FROM ({base}) AS platybus_src WHERE {quote_ident(cursor.column)} > {literal}"


def export_query(inner: str, columns: Sequence[Column]) -> str:
    """Project ``inner`` casting the columns Arrow/DuckDB cannot take as they are."""
    casts = {c.name: arrow_safe_type(c.type) for c in columns}
    if not any(casts.values()):
        return inner
    items: list[str] = []
    for column in columns:
        ref = f"platybus_out.{quote_ident(column.name)}"
        target = casts[column.name]
        if target is None:
            items.append(f"{ref} AS {quote_ident(column.name)}")
        else:
            items.append(f"CAST({ref} AS {target}) AS {quote_ident(column.name)}")
    return f"SELECT {', '.join(items)} FROM ({inner}) AS platybus_out"


def read_query(request: ReadRequest, columns: Sequence[Column], default_database: str) -> str:
    """The full statement sent to ClickHouse for a read request."""
    base = base_query(request, default_database)
    return export_query(filtered_query(base, request.cursor, columns), columns)
