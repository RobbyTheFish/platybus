"""Spark SQL building: identifiers, table names, cursor pushdown, type conversions.

The cursor value is never formatted into SQL: it is a named parameter
(``:platybus_cursor``) bound by ``spark.sql(sql, args=...)`` and cast to the cursor
column's type in Spark.
"""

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
from platybus_spark.types import conversion, sql_type, type_family

CURSOR_PARAM = "platybus_cursor"
_TIMESTAMP = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})"
    r"(?:[ T](?P<clock>\d{2}:\d{2}(?::\d{2})?)(?:\.(?P<frac>\d{1,9}))?)?"
    r"\s*(?P<tz>Z|z|[+-]\d{2}(?::?\d{2})?(?::?\d{2})?)?$"
)


@dataclass(frozen=True)
class Column:
    """A result column: name and Spark type in the JSON schema form."""

    name: str
    type: Any


def columns_from_schema(schema_json: dict[str, Any]) -> list[Column]:
    """Columns of a ``StructType.jsonValue()``."""
    return [Column(str(f["name"]), f["type"]) for f in schema_json.get("fields", [])]


def quote_ident(name: str) -> str:
    """Backtick-quote a Spark identifier."""
    if not name or "\x00" in name:
        raise ConfigError(f"invalid Spark identifier {name!r}")
    return "`" + name.replace("`", "``") + "`"


def split_name(name: str) -> list[str]:
    """Parts of a dotted name; parts may be backtick-quoted (```a.b`.c``)."""
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    i = 0
    text = name.strip()
    while i < len(text):
        ch = text[i]
        if quoted:
            if ch == "`":
                if i + 1 < len(text) and text[i + 1] == "`":
                    current.append("`")
                    i += 1
                else:
                    quoted = False
            else:
                current.append(ch)
        elif ch == "`":
            quoted = True
        elif ch == ".":
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    if quoted:
        raise ConfigError(f"unbalanced backtick in table name {name!r}")
    parts.append("".join(current))
    if any(not p.strip() for p in parts) or not 1 <= len(parts) <= 3:
        raise ConfigError(
            f"invalid table name {name!r}: expected table, database.table or catalog.database.table"
        )
    return [p.strip() for p in parts]


def table_ref(table: str) -> str:
    """A quoted reference; unqualified parts resolve against the session's current
    catalog and database (set from the URL)."""
    return ".".join(quote_ident(p) for p in split_name(table))


def base_query(request: ReadRequest) -> str:
    """The SELECT a request asks for, before cursor pushdown and conversions."""
    if request.query and request.table:
        raise ConfigError("set either query or table, not both")
    if request.path:
        raise ConfigError("sc:// sources take query or table, not path")
    if request.query:
        return strip_statement(request.query)
    if request.table:
        return f"SELECT * FROM {table_ref(request.table)}"
    raise ConfigError("sc:// source needs query or table")


# ---------------------------------------------------------------------- cursor values
def _text(value: Any) -> str:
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
        moment = value
        if moment.tzinfo is not None:
            moment = moment.astimezone(UTC).replace(tzinfo=None)
        return moment.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()
    raise ConfigError(f"unsupported cursor value type {type(value).__name__}")


def utc_timestamp_text(text: str) -> str:
    """``YYYY-MM-DD HH:MM:SS[.ffffff]`` in UTC for a date or timestamp string.

    Watermarks are stored as DuckDB prints them (``2024-01-03 10:00:00.5+03``); the
    session time zone is UTC, so the offset-free UTC text casts to the same instant.
    """
    match = _TIMESTAMP.match(text)
    if match is None:
        raise ConfigError(f"cursor value {text!r} is not a date or timestamp")
    clock = match["clock"] or "00:00:00"
    if len(clock) == 5:
        clock += ":00"
    frac = (match["frac"] or "")[:6]
    iso = f"{match['date']}T{clock}{'.' + frac.ljust(6, '0') if frac else ''}"
    tz = match["tz"]
    if tz and tz not in ("Z", "z"):
        sign, digits = tz[0], tz[1:].replace(":", "")
        digits = digits.ljust(4, "0")
        iso += f"{sign}{digits[:2]}:{digits[2:4]}"
        moment = datetime.fromisoformat(iso).astimezone(UTC).replace(tzinfo=None)
    else:
        moment = datetime.fromisoformat(iso)
    return moment.isoformat(sep=" ")


def cursor_param(value: Any, column_type: Any) -> str:
    """The text bound to ``:platybus_cursor`` for a column of ``column_type``."""
    text = _text(value)
    family = type_family(column_type)
    if family == "timestamp":
        return utc_timestamp_text(text)
    if family in ("timestamp_ntz", "date"):
        match = _TIMESTAMP.match(text)
        if match is None:
            raise ConfigError(f"cursor value {text!r} is not a date or timestamp")
        if family == "date":
            return match["date"]
        if match["tz"]:  # an instant compared with a local time: use its UTC wall clock
            return utc_timestamp_text(text)
        return text
    return text


# ---------------------------------------------------------------------- statements
def find_column(columns: Sequence[Column], name: str) -> Column:
    """The result column called ``name`` (Spark names are case-insensitive)."""
    for column in columns:
        if column.name == name:
            return column
    lowered = [c for c in columns if c.name.lower() == name.lower()]
    if len(lowered) == 1:
        return lowered[0]
    available = ", ".join(c.name for c in columns) or "none"
    raise ConfigError(f"cursor column {name!r} is not in the source result ({available})")


def filtered_query(
    base: str, cursor: CursorFilter | None, columns: Sequence[Column]
) -> tuple[str, dict[str, str]]:
    """``base`` restricted to rows past the watermark, and the parameters to bind."""
    if cursor is None or cursor.value is None:
        return base, {}
    column = find_column(columns, cursor.column)
    if not isinstance(column.type, str):
        raise ConfigError(
            f"cursor column {column.name!r} has a nested type; use a number, date or timestamp"
        )
    sql = (
        f"SELECT * FROM (\n{base}\n) AS _platybus_src "
        f"WHERE {quote_ident(column.name)} > CAST(:{CURSOR_PARAM} AS {sql_type(column.type)})"
    )
    return sql, {CURSOR_PARAM: cursor_param(cursor.value, column.type)}


def projected_query(sql: str, columns: Sequence[Column]) -> str:
    """Wrap ``sql`` with conversions for the columns Arrow / DuckDB cannot take as is."""
    exprs: list[str] = []
    converted = False
    for column in columns:
        ref = quote_ident(column.name)
        how = conversion(column.type)
        if how == "json":
            exprs.append(f"to_json({ref}) AS {ref}")
            converted = True
        elif how == "string":
            exprs.append(f"CAST({ref} AS STRING) AS {ref}")
            converted = True
        else:
            exprs.append(ref)
    if not converted:
        return sql
    return f"SELECT {', '.join(exprs)} FROM (\n{sql}\n) AS _platybus_q"


def read_query(request: ReadRequest, columns: Sequence[Column]) -> tuple[str, dict[str, str]]:
    """The statement for ``request`` and its parameters (``columns`` describe the base)."""
    sql, args = filtered_query(base_query(request), request.cursor, columns)
    return projected_query(sql, columns), args
