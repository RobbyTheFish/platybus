"""Lake catalog: ``TableFormat`` protocol and the DuckLake implementation."""

from __future__ import annotations

from platybus.catalog.base import Snapshot, TableFormat
from platybus.catalog.ducklake import DEFAULT_SCHEMAS, DuckLakeFormat, load_extension
from platybus.catalog.meta import META_SCHEMA, META_TABLES
from platybus.config.runtime import Runtime
from platybus.storage import ObjectStore, open_store


def open_table_format(runtime: Runtime, environ: dict[str, str]) -> tuple[TableFormat, ObjectStore]:
    """Build the object store and table format for a resolved runtime."""
    store = open_store(runtime.storage_url, environ)
    store.ensure()
    return (
        DuckLakeFormat(runtime.catalog_url, store, name=runtime.catalog_name, environ=environ),
        store,
    )


__all__ = [
    "DEFAULT_SCHEMAS",
    "META_SCHEMA",
    "META_TABLES",
    "DuckLakeFormat",
    "Snapshot",
    "TableFormat",
    "load_extension",
    "open_table_format",
]
