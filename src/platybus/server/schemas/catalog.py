"""Models for ``/api/catalog``."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class SchemaModel(BaseModel):
    name: str
    table_count: int


class TableModel(BaseModel):
    schema_name: str = Field(..., alias="schema", serialization_alias="schema")
    name: str
    kind: str = Field(..., description="'table' or 'view'.")
    row_count: int | None
    comment: str | None

    model_config = {"populate_by_name": True}


class ColumnInfoModel(BaseModel):
    name: str
    type: str
    nullable: bool
    position: int
    comment: str | None


class TableDetail(TableModel):
    columns: list[ColumnInfoModel]


class SnapshotModel(BaseModel):
    snapshot_id: int
    snapshot_time: datetime
    schema_version: int
    changes: dict[str, list[str]]
    author: str | None
    commit_message: str | None
    version: str = Field(
        ...,
        description="Exact value to use in AT (VERSION => ...); use this, not "
        "snapshot_id, which may lose precision in JavaScript.",
    )
