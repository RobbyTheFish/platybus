"""Mapping of DuckDB column types onto what DuckDB can write to a PostgreSQL table.

The DuckDB ``postgres`` extension maps most types itself, but some it cannot write or
writes lossily:

- ``HUGEINT`` becomes ``double precision`` (``sum()`` of a ``BIGINT`` is a ``HUGEINT``,
  so totals silently lose precision) and ``UHUGEINT`` becomes text;
- ``ENUM`` and ``STRUCT`` are rejected (Postgres needs *named* enum and composite types);
- ``MAP`` and ``UNION`` become DuckDB's display text (``{k=1}``), which nothing parses;
- nested lists become multidimensional arrays, which Postgres requires to be
  rectangular.

So the ETL casts such columns before they reach the store (see
:class:`platybus.stores.base.TypeMapper`): integers to ``DECIMAL(38,0)`` (Postgres
``numeric(38,0)``, read back exactly), enums to ``VARCHAR``, and nested values to ``JSON``
(a Postgres ``json`` column, read back as JSON text).
"""

from __future__ import annotations

import re

#: A type name ends here; a struct field *name* is followed by a space and its type.
_END = r"(?=\s*(?:,|\)|\[|$))"

#: (pattern, replacement), applied in order to an upper-case DuckDB type string.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # ENUM('a', 'b') would need a named Postgres enum type: keep the labels as text.
    (re.compile(r"\bENUM\((?:'(?:[^']|'')*'(?:\s*,\s*)?)*\)"), "VARCHAR"),
    # Fixed-size arrays become lists (Postgres arrays have no fixed size).
    (re.compile(r"\[\d+\]"), "[]"),
    # Exact integers wider than BIGINT: numeric(38,0) instead of double precision / text.
    (re.compile(r"\bU?HUGEINT\b" + _END), "DECIMAL(38,0)"),
)

_QUOTED = re.compile(r'("(?:[^"]|"")*")')
#: Nested values Postgres has no unnamed type for: the whole column is stored as JSON.
_NESTED = re.compile(r"\b(?:STRUCT|MAP|UNION)\(")


def storable_type(duckdb_type: str) -> str:
    """The type a column of ``duckdb_type`` gets in a PostgreSQL table.

    Types that are fine as they are come back unchanged; quoted struct field names are
    left alone.

    >>> storable_type("HUGEINT")
    'DECIMAL(38,0)'
    >>> storable_type("ENUM('a', 'b')[]")
    'VARCHAR[]'
    >>> storable_type("STRUCT(a INTEGER)[]")
    'JSON'
    >>> storable_type("INTEGER[3]")
    'INTEGER[]'
    """
    parts = _QUOTED.split(duckdb_type)
    unquoted = parts[::2]  # odd items are quoted identifiers
    if any(_NESTED.search(part) for part in unquoted):
        return "JSON"
    for index in range(0, len(parts), 2):
        text = parts[index]
        for pattern, replacement in _RULES:
            text = pattern.sub(replacement, text)
        parts[index] = text
    result = "".join(parts)
    if result.endswith("[][]"):  # ragged lists of lists are not Postgres arrays
        return "JSON"
    return result
