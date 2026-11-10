"""``TableFormat`` protocol: how lake tables are attached to a DuckDB connection."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import duckdb


@dataclass(frozen=True)
class Snapshot:
    """One committed version of the lake."""

    snapshot_id: int
    snapshot_time: datetime
    schema_version: int
    changes: dict[str, list[str]] = field(default_factory=dict)
    author: str | None = None
    commit_message: str | None = None
    #: Exact value for ``AT (VERSION => ...)``. Iceberg snapshot ids exceed the range
    #: JavaScript numbers represent exactly, so clients must use this string.
    version: str | None = None

    def __post_init__(self) -> None:
        if self.version is None:
            object.__setattr__(self, "version", str(self.snapshot_id))


class TableFormat(Protocol):
    """A lakehouse table format (DuckLake today, Iceberg later)."""

    #: Name the lake is attached under (``lake`` by default).
    name: str

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        """Load extensions, configure storage access and ATTACH the lake."""
        ...

    def bootstrap(self, con: duckdb.DuckDBPyConnection) -> None:
        """Create conventional schemas and Platybus service tables if missing."""
        ...

    def snapshots(self, con: duckdb.DuckDBPyConnection, table: str | None = None) -> list[Snapshot]:
        """Snapshots of the lake, newest first; filtered to those touching ``table``."""
        ...
