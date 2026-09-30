"""``/api/sql`` and ``/api/queries/{id}:cancel``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from platybus.engine.serialize import to_csv_bytes, to_json_rows, to_parquet_bytes
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.sql import (
    CancelResponse,
    ColumnModel,
    ExportFormatParam,
    SqlRequest,
    SqlResponse,
)

router = APIRouter(tags=["sql"])

_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    408: {"model": ErrorResponse},
}


@router.post(
    "/api/sql",
    response_model=SqlResponse,
    responses={
        **_ERRORS,
        200: {
            "content": {"text/csv": {}, "application/vnd.apache.parquet": {}},
            "description": "JSON by default; CSV or Parquet with ?format=",
        },
    },
)
def run_sql(
    body: SqlRequest,
    ctx: Annotated[AppContext, Depends(get_context)],
    format: Annotated[ExportFormatParam, Query(description="Result format.")] = "json",
) -> SqlResponse | Response:
    """Execute SQL against the lake with a row limit and timeout."""
    result = ctx.engine.execute(
        body.sql,
        body.params,
        max_rows=body.max_rows,
        timeout=body.timeout,
        query_id=body.query_id,
    )
    if format == "csv":
        return Response(
            to_csv_bytes(result.table),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="result.csv"'},
        )
    if format == "parquet":
        return Response(
            to_parquet_bytes(result.table),
            media_type="application/vnd.apache.parquet",
            headers={"Content-Disposition": 'attachment; filename="result.parquet"'},
        )
    return SqlResponse(
        query_id=result.query_id,
        statement_type=result.statement_type,
        columns=[ColumnModel(name=c.name, type=c.type) for c in result.columns],
        rows=to_json_rows(result.table),
        row_count=result.row_count,
        truncated=result.truncated,
        elapsed_ms=result.elapsed_ms,
    )


@router.post("/api/queries/{query_id}:cancel", response_model=CancelResponse)
def cancel_query(query_id: str, ctx: Annotated[AppContext, Depends(get_context)]) -> CancelResponse:
    """Interrupt a running query started with the same ``query_id``."""
    return CancelResponse(query_id=query_id, cancelled=ctx.engine.cancel(query_id))
