"""Atomic rebuilds of existing Iceberg tables: one ``overwrite`` commit through pyiceberg.

DuckDB-Iceberg (1.5) cannot replace a table atomically:

- there is no ``CREATE OR REPLACE TABLE``, and DROP + RENAME is two catalog calls and
  starts a new table (its snapshot history is lost);
- ``BEGIN; DELETE FROM t; INSERT INTO t ...; COMMIT`` *is* atomic and keeps the history,
  but DuckDB only writes merge-on-read deletes: every rebuild adds a position-delete file
  and keeps the old data files in the current snapshot. Measured with 200k rows: after
  30 rebuilds a full scan was ~100x slower (0.03 s -> 2.9 s; 31 data + 30 delete files),
  and DuckDB has no compaction to undo it.

So an existing table is rebuilt here, in this process, with pyiceberg: the query runs in
DuckDB and is streamed as Arrow into one catalog transaction that

1. evolves the schema when the query's columns differ (added, dropped, re-typed or
   re-ordered columns),
2. removes every current data file (a metadata-only delete), and
3. appends the new Parquet files,

and is committed as **one** metadata update. Readers see the old table or the new one,
never a missing or half-written table; the snapshot history continues, and old snapshots
stay readable with ``AT (VERSION => ...)`` until they are expired. A failure anywhere
before the commit leaves the table untouched.
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

import duckdb
import pyarrow as pa

from platybus.config.secrets import redact
from platybus.log import get_logger

if TYPE_CHECKING:
    from pyiceberg.catalog.rest import RestCatalog
    from pyiceberg.schema import Schema
    from pyiceberg.table import Table, Transaction
    from pyiceberg.types import IcebergType

    from platybus_iceberg.store import IcebergSettings

log = get_logger(__name__)

#: What DuckDB-Iceberg requests when no scope is configured; pyiceberg's own default
#: ("catalog") is rejected by Polaris, so both clients ask for the same.
DEFAULT_OAUTH2_SCOPE = "PRINCIPAL_ROLE:ALL"
#: Rows per Arrow batch read from DuckDB.
BATCH_ROWS = 122_880
#: Arrow data buffered per appended Parquet file.
CHUNK_BYTES = 128 * 1024 * 1024


def supported(settings: IcebergSettings) -> bool:
    """Whether rebuilds can go through pyiceberg (SigV4 signing would need boto3)."""
    return not settings.sigv4 and not settings.read_only


def catalog_properties(settings: IcebergSettings) -> dict[str, str]:
    """pyiceberg REST catalog properties equivalent to the store's ``ATTACH``."""
    uri = settings.uri.rstrip("/")
    props: dict[str, str] = {"uri": uri, "py-io-impl": "pyiceberg.io.pyarrow.PyArrowFileIO"}
    if settings.warehouse:
        props["warehouse"] = settings.warehouse
    if settings.token:
        props["token"] = settings.token
    elif settings.client_id and settings.client_secret:
        props["credential"] = f"{settings.client_id}:{settings.client_secret}"
        props["scope"] = settings.scope or DEFAULT_OAUTH2_SCOPE
        props["oauth2-server-uri"] = settings.oauth2_server_uri or f"{uri}/v1/oauth/tokens"
    if settings.delegation == "none":
        # pyiceberg asks for vended credentials by default; a catalog that cannot vend
        # (Polaris without STS) then refuses to load the table. DuckDB does not ask.
        props["header.X-Iceberg-Access-Delegation"] = ""
    props.update(file_io_properties(settings))
    return props


def file_io_properties(settings: IcebergSettings) -> dict[str, str]:
    """pyarrow S3 FileIO properties from the store's own S3 settings (empty = vended)."""
    if not settings.has_s3:
        return {}
    props = {"s3.region": settings.s3_region}
    if settings.s3_endpoint:
        endpoint = settings.s3_endpoint.rstrip("/")
        props["s3.endpoint"] = endpoint if "://" in endpoint else f"https://{endpoint}"
    if settings.s3_access_key_id and settings.s3_secret_access_key:
        props["s3.access-key-id"] = settings.s3_access_key_id
        props["s3.secret-access-key"] = settings.s3_secret_access_key
        if settings.s3_session_token:
            props["s3.session-token"] = settings.s3_session_token
    url_style = settings.s3_url_style or ("path" if settings.s3_endpoint else "vhost")
    props["s3.force-virtual-addressing"] = "true" if url_style == "vhost" else "false"
    return props


# ---------------------------------------------------------------------- schema evolution
def _compatible(old: IcebergType, new: IcebergType) -> bool:
    """Whether a column of type ``old`` can hold ``new`` after a legal promotion.

    Field ids are ignored (the new schema has none yet). Nested types must have the same
    shape; anything else is a type change that needs the column dropped and re-added.
    """
    from pyiceberg.types import (
        DecimalType,
        DoubleType,
        FloatType,
        IntegerType,
        ListType,
        LongType,
        MapType,
        StructType,
    )

    if isinstance(old, StructType) and isinstance(new, StructType):
        return len(old.fields) == len(new.fields) and all(
            a.name == b.name and _compatible(a.field_type, b.field_type)
            for a, b in zip(old.fields, new.fields, strict=True)
        )
    if isinstance(old, ListType) and isinstance(new, ListType):
        return _compatible(old.element_type, new.element_type)
    if isinstance(old, MapType) and isinstance(new, MapType):
        return _same(old.key_type, new.key_type) and _compatible(old.value_type, new.value_type)
    if isinstance(old, IntegerType) and isinstance(new, LongType):
        return True
    if isinstance(old, FloatType) and isinstance(new, DoubleType):
        return True
    if isinstance(old, DecimalType) and isinstance(new, DecimalType):
        return old.scale == new.scale and old.precision <= new.precision
    return bool(old == new) and old.is_primitive and new.is_primitive


def _same(old: IcebergType, new: IcebergType) -> bool:
    """Equal types, ignoring field ids."""
    from pyiceberg.types import ListType, MapType, StructType

    if isinstance(old, StructType) and isinstance(new, StructType):
        return len(old.fields) == len(new.fields) and all(
            a.name == b.name and _same(a.field_type, b.field_type)
            for a, b in zip(old.fields, new.fields, strict=True)
        )
    if isinstance(old, ListType) and isinstance(new, ListType):
        return _same(old.element_type, new.element_type)
    if isinstance(old, MapType) and isinstance(new, MapType):
        return _same(old.key_type, new.key_type) and _same(old.value_type, new.value_type)
    return bool(old == new)


def _iceberg_schema(arrow_schema: pa.Schema) -> Schema:
    from pyiceberg.catalog import Catalog

    return Catalog._convert_schema_if_needed(arrow_schema)


def evolve_schema(tx: Transaction, arrow_schema: pa.Schema) -> bool:
    """Make the table's columns those of ``arrow_schema``, inside ``tx``.

    Columns the query no longer has are dropped, new ones added, promotable types
    (int -> long, float -> double, wider decimal) promoted, and the order made the
    query's. A column whose type changed otherwise is replaced by a new column of the
    same name (the old one is renamed aside, then dropped). Every step is a schema
    update of the same transaction. Returns whether anything changed.
    """
    new = _iceberg_schema(arrow_schema)
    current = tx.table_metadata.schema()
    old_fields = {f.name: f for f in current.fields}
    new_names = [f.name for f in new.fields]
    if [f.name for f in current.fields] == new_names and all(
        _same(old_fields[f.name].field_type, f.field_type) for f in new.fields
    ):
        return False
    retyped = [
        f.name
        for f in new.fields
        if f.name in old_fields and not _compatible(old_fields[f.name].field_type, f.field_type)
    ]
    if retyped:
        with tx.update_schema() as update:
            for index, name in enumerate(retyped):
                update.rename_column(name, f"__pb_old_{index}_{name}")
    with tx.update_schema() as update:
        update.union_by_name(new)
    wanted = set(new_names)
    obsolete = [f.name for f in tx.table_metadata.schema().fields if f.name not in wanted]
    if obsolete:
        with tx.update_schema() as update:
            for name in obsolete:
                update.delete_column(name)
    if [f.name for f in tx.table_metadata.schema().fields] != new_names:
        with tx.update_schema() as update:
            update.move_first(new_names[0])
            for before, name in itertools.pairwise(new_names):
                update.move_after(name, before)
    return True


# ---------------------------------------------------------------------- arrow
def _writable_type(arrow_type: pa.DataType) -> pa.DataType:
    """``arrow_type`` as Iceberg stores it.

    DuckDB exports ``TIMESTAMPTZ`` labelled with the session time zone; Iceberg's
    ``timestamptz`` is UTC. The instants are the same, only the label changes. With
    lossless conversion DuckDB marks types with Arrow extensions: ``arrow.uuid`` is
    Iceberg's ``uuid``; ``arrow.bool8`` is a boolean; any other is written as its storage.
    """
    if isinstance(arrow_type, pa.BaseExtensionType):
        if arrow_type.extension_name == "arrow.uuid":
            return arrow_type
        if arrow_type.extension_name == "arrow.bool8":
            return pa.bool_()
        return _writable_type(arrow_type.storage_type)
    if pa.types.is_timestamp(arrow_type) and arrow_type.tz is not None:
        return pa.timestamp(arrow_type.unit, tz="UTC")
    if pa.types.is_struct(arrow_type):
        return pa.struct(
            [_writable_field(arrow_type.field(i)) for i in range(arrow_type.num_fields)]
        )
    if pa.types.is_map(arrow_type):
        return pa.map_(
            _writable_field(arrow_type.key_field),
            _writable_field(arrow_type.item_field),
            keys_sorted=arrow_type.keys_sorted,
        )
    if pa.types.is_large_list(arrow_type):
        return pa.large_list(_writable_field(arrow_type.value_field))
    if pa.types.is_list(arrow_type):
        return pa.list_(_writable_field(arrow_type.value_field))
    return arrow_type


def _writable_field(field: pa.Field) -> pa.Field:
    return field.with_type(_writable_type(field.type))


def writable_schema(schema: pa.Schema) -> pa.Schema:
    """The Arrow schema of a DuckDB result as it is written to Iceberg."""
    return pa.schema([_writable_field(field) for field in schema], metadata=schema.metadata)


def _chunks(reader: pa.RecordBatchReader, schema: pa.Schema) -> Iterator[pa.Table]:
    """The reader's batches as ``schema``, grouped into tables of about CHUNK_BYTES."""
    pending: list[pa.RecordBatch] = []
    size = 0

    def table() -> pa.Table:
        data = pa.Table.from_batches(pending, schema=reader.schema)
        return data if data.schema == schema else data.cast(schema)

    for batch in reader:
        if batch.num_rows == 0:
            continue
        pending.append(batch)
        size += batch.nbytes
        if size >= CHUNK_BYTES:
            yield table()
            pending, size = [], 0
    if pending:
        yield table()


@contextmanager
def _lossless_arrow(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    """Export DuckDB-specific types losslessly (``UUID`` as ``arrow.uuid``, not text)."""
    row = con.execute("SELECT current_setting('arrow_lossless_conversion')").fetchone()
    previous = bool(row and row[0])
    if not previous:
        con.execute("SET SESSION arrow_lossless_conversion = true")
    try:
        yield
    finally:
        if not previous:
            con.execute("SET SESSION arrow_lossless_conversion = false")


# ---------------------------------------------------------------------- writer
class TableOverwriter:
    """Replaces the contents (and if needed the schema) of existing tables atomically."""

    def __init__(self, settings: IcebergSettings, secrets: list[str]) -> None:
        self.settings = settings
        self._secrets = secrets
        self._catalog: RestCatalog | None = None
        self._lock = threading.Lock()

    @property
    def catalog(self) -> RestCatalog:
        with self._lock:
            if self._catalog is None:
                from pyiceberg.catalog.rest import RestCatalog

                self._catalog = RestCatalog("platybus", **catalog_properties(self.settings))
            return self._catalog

    def _table(self, schema: str, name: str) -> Table:
        table: Table = self.catalog.load_table((schema, name))
        if self.settings.has_s3:
            # The catalog may advertise its own storage endpoint (often one only reachable
            # from inside its network): use the store's S3 settings, as DuckDB does.
            from pyiceberg.io import load_file_io
            from pyiceberg.table import Table as IcebergTable

            io = load_file_io(file_io_properties(self.settings), table.metadata.location)
            table = IcebergTable(
                table.name(),
                metadata=table.metadata,
                metadata_location=table.metadata_location,
                io=io,
                catalog=self.catalog,
            )
        return table

    def overwrite(
        self, con: duckdb.DuckDBPyConnection, schema: str, name: str, select_sql: str
    ) -> None:
        """Replace ``schema.name`` with the rows of ``select_sql`` in one commit.

        Raises :class:`duckdb.Error` (as the DuckDB-only path would) on any failure; the
        message has the store's secrets redacted.
        """
        from pyiceberg.expressions import AlwaysTrue

        try:
            with _lossless_arrow(con):
                reader = con.execute(select_sql).to_arrow_reader(BATCH_ROWS)
                table = self._table(schema, name)
                with table.transaction() as tx:
                    target = writable_schema(reader.schema)
                    evolved = evolve_schema(tx, target)
                    tx.delete(AlwaysTrue())
                    for chunk in _chunks(reader, target):
                        tx.append(chunk)
        except duckdb.Error:
            raise
        except Exception as exc:
            detail = redact(f"{type(exc).__name__}: {exc}", self._secrets)
            raise duckdb.IOException(
                f"cannot replace Iceberg table {schema}.{name}: {detail}"
            ) from None
        log.debug("iceberg table overwritten", table=f"{schema}.{name}", evolved=evolved)
