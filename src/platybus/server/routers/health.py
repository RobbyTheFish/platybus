"""``/api/health`` — liveness of the hub server (not project-scoped)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from platybus import __version__
from platybus.server.context import HubContext, get_hub
from platybus.server.schemas.common import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/api/health", response_model=HealthResponse)
def health(hub: Annotated[HubContext, Depends(get_hub)]) -> HealthResponse:
    """Liveness plus basic deployment facts; never opens a project."""
    default = hub.default_id()
    ctx = hub.peek(default)
    info = ctx.engine.primary.describe() if ctx is not None else {}
    mode = ctx.runtime.mode if ctx is not None else (hub.mode or "lite")
    return HealthResponse(
        status="ok",
        version=__version__,
        hub=hub.hub.name,
        single=hub.hub.is_single,
        projects=[ref.id for ref in hub.hub.refs()],
        project=default or "",
        mode=mode,
        catalog=info.get("catalog", ""),
        storage=info.get("location", ""),
        auth=bool(hub.hub.config.server.token),
    )
