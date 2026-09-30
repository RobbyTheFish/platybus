"""``/api/health``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from platybus import __version__
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/api/health", response_model=HealthResponse)
def health(ctx: Annotated[AppContext, Depends(get_context)]) -> HealthResponse:
    """Liveness and basic deployment facts."""
    catalog = ctx.runtime.catalog_url.split(":", 1)[0].replace("postgresql", "postgres")
    return HealthResponse(
        status="ok",
        version=__version__,
        project=ctx.project.name,
        mode=ctx.runtime.mode,
        catalog=catalog,
        storage=ctx.engine.store.uri,
        auth=bool(ctx.project.config.server.token),
    )
