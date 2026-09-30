"""SQL quoting helpers (leaf module, no DuckDB import).

Identifiers and literals derived from user input must be quoted with these helpers,
never interpolated with f-strings. Re-exported by :mod:`platybus.engine`.
"""

from __future__ import annotations

import re

_SIMPLE_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def quote_ident(name: str) -> str:
    """Quote one SQL identifier: ``my table`` → ``"my table"``."""
    if not name:
        raise ValueError("empty SQL identifier")
    if "\x00" in name:
        raise ValueError("NUL byte in SQL identifier")
    return '"' + name.replace('"', '""') + '"'


def quote_qualified(*parts: str) -> str:
    """Quote a dotted name part by part: ``("raw", "orders")`` → ``"raw"."orders"``."""
    return ".".join(quote_ident(p) for p in parts)


def quote_literal(value: str) -> str:
    """Quote a SQL string literal: ``it's`` → ``'it''s'``."""
    if "\x00" in value:
        raise ValueError("NUL byte in SQL literal")
    return "'" + value.replace("'", "''") + "'"


def split_qualified(name: str, *, default_schema: str | None = None) -> tuple[str, str]:
    """Split ``schema.table`` (unquoted) into parts; ``table`` uses ``default_schema``."""
    schema, dot, table = name.rpartition(".")
    if not dot:
        if default_schema is None:
            raise ValueError(f"expected schema.table, got {name!r}")
        return default_schema, name
    if not schema or not table:
        raise ValueError(f"invalid table name {name!r}")
    return schema, table


def is_simple_ident(name: str) -> bool:
    return bool(_SIMPLE_IDENT.match(name))
