"""Mapping of DuckDB column types onto what DuckDB can write to an Iceberg table.

DuckDB-Iceberg rejects ``CREATE TABLE`` with types the Iceberg spec has no equivalent
for ("Column type SMALLINT is not a valid Iceberg Type"). Sources routinely have such
columns (``smallint`` in Postgres, ``ENUM`` in MySQL, ``JSON`` anywhere), so a new table
is created from a query whose columns are cast to the nearest storable type.

Inserts into an existing table need nothing: DuckDB casts to the column types itself.
"""

from __future__ import annotations

import re

import duckdb

from platybus.sqlutil import quote_ident

#: A type name ends here; a struct field *name* is followed by a space and its type.
_END = r"(?=\s*(?:,|\)|\[|$))"

#: (pattern, replacement), applied in order to an upper-case DuckDB type string.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # ENUM('a', 'b') has no Iceberg equivalent: keep the labels as text.
    (re.compile(r"\bENUM\((?:'(?:[^']|'')*'(?:\s*,\s*)?)*\)"), "VARCHAR"),
    # Fixed-size arrays become lists.
    (re.compile(r"\[\d+\]"), "[]"),
    (re.compile(r"\bTIMESTAMP_(?:NS|MS|S)\b" + _END), "TIMESTAMP"),
    # Iceberg has no time with an offset; text keeps the offset (casting to TIME drops it).
    (re.compile(r"(?<![A-Z_])TIME WITH TIME ZONE" + _END), "VARCHAR"),
    (re.compile(r"\b(?:TINYINT|SMALLINT|UTINYINT|USMALLINT)\b" + _END), "INTEGER"),
    (re.compile(r"\bUINTEGER\b" + _END), "BIGINT"),
    (re.compile(r"\bUBIGINT\b" + _END), "DECIMAL(20,0)"),
    (re.compile(r"\bUHUGEINT\b" + _END), "DECIMAL(38,0)"),
    (re.compile(r"\b(?:JSON|INTERVAL|BIT|BIGNUM|VARINT)\b" + _END), "VARCHAR"),
)

_QUOTED = re.compile(r'("(?:[^"]|"")*")')
#: A tagged union anywhere in a type: the whole column is stored as text.
_UNION = re.compile(r"\bUNION\(")


def storable_type(duckdb_type: str) -> str:
    """The type a column of ``duckdb_type`` gets in an Iceberg table.

    Works on nested types too (``STRUCT(a SMALLINT, b JSON[])``); quoted field names are
    left alone. Types that are fine as they are come back unchanged.

    >>> storable_type("SMALLINT")
    'INTEGER'
    >>> storable_type("STRUCT(a UTINYINT, b JSON[])")
    'STRUCT(a INTEGER, b VARCHAR[])'
    >>> storable_type("TIMESTAMP WITH TIME ZONE")
    'TIMESTAMP WITH TIME ZONE'
    """
    parts = _QUOTED.split(duckdb_type)
    if any(_UNION.search(part) for part in parts[::2]):
        return "VARCHAR"
    for index in range(0, len(parts), 2):  # odd items are quoted identifiers
        text = parts[index]
        for pattern, replacement in _RULES:
            text = pattern.sub(replacement, text)
        parts[index] = text
    return "".join(parts)


def storable_select(con: duckdb.DuckDBPyConnection, select_sql: str) -> str:
    """``select_sql`` with every column an Iceberg table cannot hold cast to one it can.

    Returns the query unchanged when nothing needs a cast, or when it cannot be described
    (the following ``CREATE TABLE`` then reports the real error).
    """
    try:
        described = con.execute(f"DESCRIBE SELECT * FROM (\n{select_sql}\n) AS _src").fetchall()
    except duckdb.Error:
        return select_sql
    columns: list[str] = []
    changed = False
    for row in described:
        name, source_type = str(row[0]), str(row[1])
        target_type = storable_type(source_type)
        if target_type == source_type:
            columns.append(quote_ident(name))
        else:
            changed = True
            columns.append(f"CAST({quote_ident(name)} AS {target_type}) AS {quote_ident(name)}")
    if not changed:
        return select_sql
    return f"SELECT {', '.join(columns)} FROM (\n{select_sql}\n) AS _src"
