"""Query results as Arrow tables plus metadata."""

from __future__ import annotations

from dataclasses import dataclass

import pyarrow as pa


@dataclass(frozen=True)
class Column:
    name: str
    type: str


@dataclass(frozen=True)
class QueryResult:
    """Result of one interactive query.

    ``table`` holds at most ``max_rows`` rows; ``truncated`` tells whether more existed.
    Statements without a result set (DDL) have no columns and zero rows.
    """

    query_id: str
    columns: list[Column]
    table: pa.Table
    truncated: bool
    elapsed_ms: float
    statement_type: str

    @property
    def row_count(self) -> int:
        return int(self.table.num_rows)

    def scalar(self) -> object:
        """First column of the first row (``None`` for empty results)."""
        if self.table.num_rows == 0 or self.table.num_columns == 0:
            return None
        return self.table.column(0)[0].as_py()

    def rows(self) -> list[tuple[object, ...]]:
        cols = [c.to_pylist() for c in self.table.columns]
        return list(zip(*cols, strict=True)) if cols else []
