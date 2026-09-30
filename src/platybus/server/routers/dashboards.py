"""``/api/dashboards`` — dashboards as code: specs, widget queries, filter options."""

from __future__ import annotations

import threading
from typing import Annotated

from fastapi import APIRouter, Depends

from platybus.config.dashboards import DataWidget
from platybus.dashboards import DashboardService
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.dashboards import (
    DashboardDetail,
    DashboardSummaryModel,
    DashboardWidgetModel,
    FilterOptionsResponse,
    WidgetQueryRequest,
    WidgetQueryResponse,
)
from platybus.server.schemas.sql import ColumnModel

router = APIRouter(prefix="/api/dashboards", tags=["dashboards"])

_lock = threading.Lock()
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}


def get_service(ctx: Annotated[AppContext, Depends(get_context)]) -> DashboardService:
    """One :class:`DashboardService` (and result cache) per server process."""
    with _lock:
        service = ctx.services.get("dashboards")
        if not isinstance(service, DashboardService):
            service = DashboardService(ctx.project, ctx.engine)
            ctx.services["dashboards"] = service
        return service


Service = Annotated[DashboardService, Depends(get_service)]


@router.get("", response_model=list[DashboardSummaryModel])
def list_dashboards(service: Service) -> list[DashboardSummaryModel]:
    """Dashboards in ``dashboards/``; invalid files are listed with an ``error``."""
    return [
        DashboardSummaryModel(
            id=d.id,
            title=d.title,
            description=d.description,
            widget_count=d.widget_count,
            error=d.error,
        )
        for d in service.summaries()
    ]


@router.get("/{dashboard_id}", response_model=DashboardDetail, responses=_ERRORS)
def get_dashboard(dashboard_id: str, service: Service) -> DashboardDetail:
    """Full dashboard spec with every widget's SQL."""
    dash = service.get(dashboard_id)
    spec = dash.spec
    return DashboardDetail(
        id=dash.id,
        title=spec.title,
        description=spec.description,
        refresh=spec.refresh,
        refresh_seconds=spec.refresh_seconds,
        filters=list(spec.filters),
        widgets=[
            DashboardWidgetModel(
                id=w.id or "",
                type=w.type,
                title=w.title,
                description=w.description,
                width=w.width,
                height=w.height,
                sql=dash.sql.get(w.id or ""),
                sql_file=w.sql_file if isinstance(w, DataWidget) else None,
                queryable=w.queryable,
                spec=w,
            )
            for w in spec.widgets
        ],
    )


@router.post(
    "/{dashboard_id}/widgets/{widget_id}:query",
    response_model=WidgetQueryResponse,
    responses={**_ERRORS, 408: {"model": ErrorResponse}},
)
def query_widget(
    dashboard_id: str, widget_id: str, body: WidgetQueryRequest, service: Service
) -> WidgetQueryResponse:
    """Run a widget's query with filter values; results are cached per lake snapshot."""
    result = service.query_widget(dashboard_id, widget_id, body.filters, force=body.force)
    return WidgetQueryResponse(
        widget_id=widget_id,
        columns=[ColumnModel(name=c.name, type=c.type) for c in result.columns],
        rows=result.rows,
        row_count=result.row_count,
        truncated=result.truncated,
        cached=result.cached,
        elapsed_ms=result.elapsed_ms,
        snapshot_id=result.snapshot_id,
        params=result.params,
    )


@router.get(
    "/{dashboard_id}/filters/{name}/options",
    response_model=FilterOptionsResponse,
    responses=_ERRORS,
)
def filter_options(dashboard_id: str, name: str, service: Service) -> FilterOptionsResponse:
    """Choices of a select filter (static options or the ``options_sql`` result)."""
    return FilterOptionsResponse(name=name, options=service.filter_options(dashboard_id, name))
