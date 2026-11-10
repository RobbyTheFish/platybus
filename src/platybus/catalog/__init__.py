"""Lake catalog: ``TableFormat`` protocol, the DuckLake implementation, service tables."""

from __future__ import annotations

from platybus.catalog.base import Snapshot, TableFormat
from platybus.catalog.ducklake import DEFAULT_SCHEMAS, DuckLakeFormat, load_extension
from platybus.catalog.meta import DATA_SCHEMAS, META_SCHEMA, META_TABLES

__all__ = [
    "DATA_SCHEMAS",
    "DEFAULT_SCHEMAS",
    "META_SCHEMA",
    "META_TABLES",
    "DuckLakeFormat",
    "Snapshot",
    "TableFormat",
    "load_extension",
]
