"""Catalog introspection: schemas, tables, columns of the lake."""

from __future__ import annotations

from dataclasses import dataclass

from platybus.engine.core import Engine
from platybus.errors import NotFoundError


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


def list_schemas(engine: Engine) -> list[SchemaInfo]:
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
            [engine.lake],
        ).fetchall()
    return [SchemaInfo(name=r[0], table_count=int(r[1])) for r in rows]


def list_tables(engine: Engine, schema: str | None = None) -> list[TableInfo]:
    with engine.connection() as con:
        rows = con.execute(
            """
            SELECT schema_name, table_name, 'table', estimated_size, comment
              FROM duckdb_tables() WHERE database_name = $lake
            UNION ALL
            SELECT schema_name, view_name, 'view', NULL, comment
              FROM duckdb_views() WHERE database_name = $lake AND NOT internal
            ORDER BY 1, 2
            """,
            {"lake": engine.lake},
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
    ]
    if schema is not None:
        if schema not in {s.name for s in list_schemas(engine)}:
            raise NotFoundError(f"schema '{schema}' does not exist")
        tables = [t for t in tables if t.schema == schema]
    return tables


def get_table(engine: Engine, schema: str, name: str) -> TableInfo:
    for table in list_tables(engine, schema):
        if table.name == name:
            return table
    raise NotFoundError(f"table '{schema}.{name}' does not exist")


def list_columns(engine: Engine, schema: str, table: str) -> list[ColumnInfo]:
    get_table(engine, schema, table)
    with engine.connection() as con:
        rows = con.execute(
            """
            SELECT column_name, data_type, is_nullable, column_index, comment
              FROM duckdb_columns()
             WHERE database_name = ? AND schema_name = ? AND table_name = ?
             ORDER BY column_index
            """,
            [engine.lake, schema, table],
        ).fetchall()
    return [
        ColumnInfo(name=r[0], type=r[1], nullable=bool(r[2]), position=int(r[3]), comment=r[4])
        for r in rows
    ]
