"""Models for ``/api/sql`` and ``/api/queries``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


class SqlRequest(BaseModel):
    sql: str = Field(..., min_length=1, description="SQL to execute against the lake.")
    params: dict[str, JsonScalar] | list[JsonScalar] | None = Field(
        None, description="Positional (?) or named ($name) parameters."
    )
    max_rows: int | None = Field(None, ge=1, le=1_000_000, description="Row limit.")
    timeout: float | None = Field(None, gt=0, le=3600, description="Timeout in seconds.")
    query_id: str | None = Field(
        None,
        pattern=r"^[A-Za-z0-9_\-]{1,64}$",
        description="Client-chosen id, used to cancel the query.",
    )


class ColumnModel(BaseModel):
    name: str
    type: str


class SqlResponse(BaseModel):
    query_id: str
    statement_type: str
    columns: list[ColumnModel]
    rows: list[list[JsonValue]]
    row_count: int
    truncated: bool = Field(..., description="True when more rows existed than max_rows.")
    elapsed_ms: float


class CancelResponse(BaseModel):
    query_id: str
    cancelled: bool


ExportFormatParam = Literal["json", "csv", "parquet"]
