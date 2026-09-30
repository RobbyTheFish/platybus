"""``/api/catalog`` — browse schemas, tables, columns and snapshots."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from platybus.engine.introspect import get_table, list_columns, list_schemas, list_tables
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.catalog import (
    ColumnInfoModel,
    SchemaModel,
    SnapshotModel,
    TableDetail,
    TableModel,
)
from platybus.server.schemas.common import ErrorResponse

router = APIRouter(prefix="/api/catalog", tags=["catalog"])
Ctx = Annotated[AppContext, Depends(get_context)]
_404: dict[int | str, dict[str, object]] = {404: {"model": ErrorResponse}}


@router.get("/schemas", response_model=list[SchemaModel])
def schemas(ctx: Ctx) -> list[SchemaModel]:
    """Schemas in the lake with their table counts."""
    return [SchemaModel(name=s.name, table_count=s.table_count) for s in list_schemas(ctx.engine)]


@router.get("/tables", response_model=list[TableModel], responses=_404)
def tables(
    ctx: Ctx,
    schema: Annotated[str | None, Query(description="Only tables of this schema.")] = None,
) -> list[TableModel]:
    """Tables and views in the lake."""
    return [
        TableModel(
            schema=t.schema, name=t.name, kind=t.kind, row_count=t.row_count, comment=t.comment
        )
        for t in list_tables(ctx.engine, schema)
    ]


@router.get("/tables/{schema}/{table}", response_model=TableDetail, responses=_404)
def table_detail(schema: str, table: str, ctx: Ctx) -> TableDetail:
    """One table with its columns."""
    info = get_table(ctx.engine, schema, table)
    return TableDetail(
        schema=info.schema,
        name=info.name,
        kind=info.kind,
        row_count=info.row_count,
        comment=info.comment,
        columns=[
            ColumnInfoModel(
                name=c.name,
                type=c.type,
                nullable=c.nullable,
                position=c.position,
                comment=c.comment,
            )
            for c in list_columns(ctx.engine, schema, table)
        ],
    )


@router.get("/snapshots", response_model=list[SnapshotModel])
def snapshots(
    ctx: Ctx,
    table: Annotated[str | None, Query(description="schema.table to filter by.")] = None,
    limit: Annotated[int, Query(ge=1, le=10_000)] = 100,
) -> list[SnapshotModel]:
    """Lake snapshots (newest first), for time travel with ``AT (VERSION => n)``."""
    return [
        SnapshotModel(
            snapshot_id=s.snapshot_id,
            snapshot_time=s.snapshot_time,
            schema_version=s.schema_version,
            changes=s.changes,
            author=s.author,
            commit_message=s.commit_message,
        )
        for s in ctx.engine.snapshots(table)[:limit]
    ]
