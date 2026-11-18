"""Catalog introspection: schemas, tables, columns of a store."""

from __future__ import annotations

from dataclasses import dataclass

from platybus.engine.core import Engine
from platybus.errors import NotFoundError
from platybus.sqlutil import quote_qualified

#: (name, type) DuckDB reports for the columns of a table whose metadata is not loaded yet.
_UNLOADED = ("__", "UNKNOWN")


@dataclass(frozen=True)
class SchemaInfo:
    name: str
    table_count: int


@dataclass(frozen=True)
class TableInfo:
    schema: str
    name: str
    kind: str  # "table" | "view"
    row_count: int | None
    comment: str | None

    @property
    def qualified(self) -> str:
        return f"{self.schema}.{self.name}"


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    type: str
    nullable: bool
    position: int
    comment: str | None


def _catalog(engine: Engine, store: str | None) -> tuple[str, frozenset[str]]:
    """Catalog name and hidden schemas of ``store`` (default: the primary store)."""
    backend = engine.store(store)
    return backend.name, backend.hidden_schemas


def list_schemas(engine: Engine, store: str | None = None) -> list[SchemaInfo]:
    catalog, hidden = _catalog(engine, store)
    with engine.connection() as con:
        rows = con.execute(
            """
            SELECT s.schema_name,
                   (SELECT count(*) FROM duckdb_tables() t
                     WHERE t.database_name = s.database_name AND t.schema_name = s.schema_name)
                 + (SELECT count(*) FROM duckdb_views() v
                     WHERE v.database_name = s.database_name AND v.schema_name = s.schema_name
                       AND NOT v.internal)
            FROM duckdb_schemas() s
            WHERE s.database_name = ? AND NOT s.internal
            ORDER BY s.schema_name
            """,
            [catalog],
        ).fetchall()
    return [SchemaInfo(name=r[0], table_count=int(r[1])) for r in rows if r[0] not in hidden]


def list_tables(
    engine: Engine, schema: str | None = None, store: str | None = None
) -> list[TableInfo]:
    catalog, hidden = _catalog(engine, store)
    with engine.connection() as con:
        rows = con.execute(
            """
            SELECT schema_name, table_name, 'table', estimated_size, comment
              FROM duckdb_tables() WHERE database_name = $catalog
            UNION ALL
            SELECT schema_name, view_name, 'view', NULL, comment
              FROM duckdb_views() WHERE database_name = $catalog AND NOT internal
            ORDER BY 1, 2
            """,
            {"catalog": catalog},
        ).fetchall()
    tables = [
        TableInfo(
            schema=r[0],
            name=r[1],
            kind=r[2],
            row_count=None if r[3] is None else int(r[3]),
            comment=r[4],
        )
        for r in rows
        if r[0] not in hidden
    ]
    if schema is not None:
        if schema not in {s.name for s in list_schemas(engine, store)}:
            raise NotFoundError(f"schema '{schema}' does not exist")
        tables = [t for t in tables if t.schema == schema]
    return tables


def get_table(engine: Engine, schema: str, name: str, store: str | None = None) -> TableInfo:
    for table in list_tables(engine, schema, store):
        if table.name == name:
            return table
    raise NotFoundError(f"table '{schema}.{name}' does not exist")


def list_columns(
    engine: Engine, schema: str, table: str, store: str | None = None
) -> list[ColumnInfo]:
    get_table(engine, schema, table, store)
    catalog, _ = _catalog(engine, store)
    query = """
        SELECT column_name, data_type, is_nullable, column_index, comment
          FROM duckdb_columns()
         WHERE database_name = ? AND schema_name = ? AND table_name = ?
         ORDER BY column_index
    """
    params = [catalog, schema, table]
    with engine.connection() as con:
        rows = con.execute(query, params).fetchall()
        if any(r[0] == _UNLOADED[0] and r[1] == _UNLOADED[1] for r in rows):
            # Catalogs that load table metadata lazily (Iceberg) list a placeholder
            # column until the table is bound once.
            con.execute(f"SELECT * FROM {quote_qualified(catalog, schema, table)} LIMIT 0")
            rows = con.execute(query, params).fetchall()
    return [
        ColumnInfo(name=r[0], type=r[1], nullable=bool(r[2]), position=int(r[3]), comment=r[4])
        for r in rows
    ]
