"""``/api/pipelines`` — list, inspect and run pipelines."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from platybus.etl import service
from platybus.scheduler import PipelineService
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.pipelines import (
    PipelineDetail,
    PipelineSummary,
    RunQueued,
    RunRequest,
)

router = APIRouter(tags=["pipelines"])
Ctx = Annotated[AppContext, Depends(get_context)]
_404: dict[int | str, dict[str, object]] = {404: {"model": ErrorResponse}}
_RUN_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse, "description": "The pipeline is already running."},
}


def pipeline_service(ctx: AppContext) -> PipelineService:
    """The server's pipeline service (created on demand when not started with the app)."""
    svc = ctx.services.get("scheduler")
    if not isinstance(svc, PipelineService):
        svc = PipelineService(ctx.engine, ctx.project, schedules=False)
        ctx.services["scheduler"] = svc
    return svc


@router.get("/api/pipelines", response_model=list[PipelineSummary])
def list_pipelines(ctx: Ctx) -> list[PipelineSummary]:
    """Pipelines in ``pipelines/`` with schedule, next and last run."""
    svc = pipeline_service(ctx)
    rows = service.list_pipeline_summaries(ctx.engine, ctx.project, svc.next_run_at)
    return [PipelineSummary.model_validate(r) for r in rows]


@router.get("/api/pipelines/{name}", response_model=PipelineDetail, responses=_404)
def get_pipeline(name: str, ctx: Ctx) -> PipelineDetail:
    """One pipeline with its parsed spec and the models it builds."""
    svc = pipeline_service(ctx)
    return PipelineDetail.model_validate(
        service.pipeline_detail(ctx.engine, ctx.project, name, svc.next_run_at)
    )


@router.post(
    "/api/pipelines/{name}:run",
    response_model=RunQueued,
    status_code=202,
    responses=_RUN_ERRORS,
)
def run_pipeline(name: str, ctx: Ctx, body: RunRequest | None = None) -> RunQueued:
    """Queue a run; poll ``GET /api/runs/{run_id}`` for progress."""
    req = body or RunRequest()  # type: ignore[call-arg]
    run = pipeline_service(ctx).submit(
        name, select=req.select, full_refresh=req.full_refresh, trigger=req.trigger
    )
    return RunQueued(run_id=run.run_id, pipeline=run.pipeline)
