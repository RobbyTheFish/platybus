"""Models for ``/api/dashboards``."""

from __future__ import annotations

from pydantic import BaseModel, Field

from platybus.config.dashboards import DateRange, FilterSpec, Widget
from platybus.server.schemas.sql import ColumnModel, JsonScalar, JsonValue

type FilterInput = DateRange | str | int | float | bool | None


class DashboardSummaryModel(BaseModel):
    id: str = Field(..., description="File stem of dashboards/<id>.yml.")
    title: str
    description: str | None
    widget_count: int
    error: str | None = Field(None, description="Validation error if the file is invalid.")


class DashboardWidgetModel(BaseModel):
    id: str
    type: str = Field(..., description="kpi | line | bar | area | pie | table | markdown")
    title: str | None
    description: str | None
    width: int = Field(..., description="Grid columns out of 12.")
    height: int | None
    sql: str | None = Field(None, description="Query text (sql_file content resolved).")
    sql_file: str | None = None
    queryable: bool = Field(..., description="False for markdown widgets.")
    spec: Widget = Field(..., description="The widget as written in YAML (ids resolved).")


class DashboardDetail(BaseModel):
    id: str
    title: str
    description: str | None
    refresh: str | None = Field(None, description="Refresh interval as written, e.g. 5m.")
    refresh_seconds: int | None
    filters: list[FilterSpec]
    widgets: list[DashboardWidgetModel]


class WidgetQueryRequest(BaseModel):
    filters: dict[str, FilterInput] = Field(
        default_factory=dict,
        description="Filter values by name: a scalar, a daterange preset or {from, to}. "
        "Missing filters use their default.",
    )
    force: bool = Field(False, description="Bypass the result cache.")


class WidgetQueryResponse(BaseModel):
    widget_id: str
    columns: list[ColumnModel]
    rows: list[list[JsonValue]]
    row_count: int
    truncated: bool = Field(..., description="True when the engine row limit cut the result.")
    cached: bool = Field(..., description="Served from the result cache.")
    elapsed_ms: float = Field(..., description="Query time of the (original) execution.")
    snapshot_id: int | None = Field(..., description="Lake snapshot the result was read at.")
    params: dict[str, JsonScalar] = Field(
        ..., description="Parameters bound into the query (resolved filter values)."
    )


class FilterOptionsResponse(BaseModel):
    name: str
    options: list[JsonScalar]
