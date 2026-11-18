"""SQL helpers shared by the synthetic datasets.

The data is generated inside DuckDB from ``range()`` with integer hashing instead of
``random()``: the same row number always gives the same values, on every machine and at
any degree of parallelism, so row counts and contents are reproducible.
"""

from __future__ import annotations

from collections.abc import Sequence

from platybus.datasets import DatasetContext
from platybus.etl.sql import create_table_as, qualified
from platybus.sqlutil import quote_literal

_MASK = 4294967296  # 2**32


def rnd(expr: str, salt: int) -> str:
    """A uniform DOUBLE in [0, 1) derived from the BIGINT ``expr`` and a salt."""
    first = f"((({expr}) * 2654435761 + {salt * 40503 + 7919}) % {_MASK})"
    mixed = f"((xor({first}, {first} >> 13) * 1597334677) % {_MASK})"
    return f"(xor({mixed}, {mixed} >> 16) / {float(_MASK)})"


def pick(values: Sequence[str], r: str) -> str:
    """One of ``values`` (uniformly) for a uniform ``r`` in [0, 1)."""
    items = ", ".join(quote_literal(v) for v in values)
    return f"([{items}])[1 + floor({r} * {len(values)})::INTEGER]"


def weighted(choices: Sequence[tuple[str, float]], r: str) -> str:
    """One of the values, with the given relative weights, for a uniform ``r``."""
    total = sum(w for _, w in choices)
    acc = 0.0
    branches = []
    for value, weight in choices[:-1]:
        acc += weight / total
        branches.append(f"WHEN {r} < {acc:.6f} THEN {quote_literal(value)}")
    return f"CASE {' '.join(branches)} ELSE {quote_literal(choices[-1][0])} END"


def create_tables(ctx: DatasetContext, tables: Sequence[tuple[str, str]]) -> dict[str, int]:
    """(Re)create each ``(name, select_sql)`` in the target schema; returns row counts."""

    counts: dict[str, int] = {}
    with ctx.engine.connection() as con:
        for name, select_sql in tables:
            create_table_as(con, ctx.store, ctx.schema, name, select_sql)
            row = con.execute(
                f"SELECT count(*) FROM {qualified(ctx.store.name, ctx.schema, name)}"
            ).fetchone()
            counts[name] = int(row[0]) if row else 0
    return counts
