"""``/api/runs`` — pipeline run history."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from platybus.etl import history, service
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.pipelines import RunDetail, RunStatusLiteral, RunSummary

router = APIRouter(tags=["runs"])
Ctx = Annotated[AppContext, Depends(get_context)]
_404: dict[int | str, dict[str, object]] = {404: {"model": ErrorResponse}}


@router.get("/api/runs", response_model=list[RunSummary])
def list_runs(
    ctx: Ctx,
    pipeline: Annotated[str | None, Query(description="Only runs of this pipeline.")] = None,
    status: Annotated[RunStatusLiteral | None, Query(description="Filter by status.")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 50,
) -> list[RunSummary]:
    """Run history, newest first."""
    runs = history.list_runs(ctx.engine, pipeline=pipeline, status=status, limit=limit)
    return [RunSummary.model_validate(service.run_summary(r)) for r in runs]


@router.get("/api/runs/{run_id}", response_model=RunDetail, responses=_404)
def get_run(run_id: str, ctx: Ctx) -> RunDetail:
    """One run with per-step statistics and its log."""
    return RunDetail.model_validate(service.run_detail(history.get_run(ctx.engine, run_id)))
