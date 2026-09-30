"""``/api/models`` — SQL models and their compiled SQL."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from platybus.etl import service
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.pipelines import ModelDetail, ModelSummary

router = APIRouter(tags=["models"])
Ctx = Annotated[AppContext, Depends(get_context)]
_404: dict[int | str, dict[str, object]] = {404: {"model": ErrorResponse}}


@router.get(
    "/api/models", response_model=list[ModelSummary], responses={400: {"model": ErrorResponse}}
)
def list_models(ctx: Ctx) -> list[ModelSummary]:
    """SQL models in ``models/`` in execution order."""
    return [ModelSummary.model_validate(m) for m in service.list_model_summaries(ctx.project)]


@router.get("/api/models/{schema}/{name}", response_model=ModelDetail, responses=_404)
def get_model(schema: str, name: str, ctx: Ctx) -> ModelDetail:
    """One model with raw and compiled SQL."""
    return ModelDetail.model_validate(
        service.model_detail(ctx.engine, ctx.project, f"{schema}.{name}")
    )
