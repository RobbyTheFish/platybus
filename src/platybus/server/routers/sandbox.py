"""Hub-level API of the sandbox: local containers that emulate storage and sources.

Starting is asynchronous (image pulls can take minutes): ``POST /api/sandbox:start``
answers 202 and clients poll ``GET /api/sandbox``.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from platybus.sandbox.manager import SandboxManager, get_manager
from platybus.sandbox.runner import SandboxStatus
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.sandbox import (
    SandboxLogsModel,
    SandboxStartRequest,
    SandboxStatusModel,
    SandboxStopRequest,
)

router = APIRouter(tags=["sandbox"])
Manager = Annotated[SandboxManager, Depends(get_manager)]
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}


def status_model(status: SandboxStatus) -> SandboxStatusModel:
    return SandboxStatusModel.model_validate(asdict(status))


@router.get("/api/sandbox", response_model=SandboxStatusModel)
def sandbox_status(manager: Manager) -> SandboxStatusModel:
    """Sandbox services and their state. Answers even without Docker
    (``available: false`` with the reason)."""
    return status_model(manager.status())


@router.post(
    "/api/sandbox:start", response_model=SandboxStatusModel, status_code=202, responses=_ERRORS
)
def start_sandbox(manager: Manager, body: SandboxStartRequest | None = None) -> SandboxStatusModel:
    """Start the sandbox (or the named services with their dependencies) in the background.

    Poll ``GET /api/sandbox``: ``state`` stays ``starting`` until every started service is
    healthy; a failed start shows as ``state: error`` with ``error``.
    """
    services = body.services if body is not None else None
    return status_model(manager.start(services))


@router.post("/api/sandbox:stop", response_model=SandboxStatusModel, responses=_ERRORS)
def stop_sandbox(manager: Manager, body: SandboxStopRequest | None = None) -> SandboxStatusModel:
    """Stop and remove the sandbox containers, or only ``services`` (``volumes: true`` also
    deletes their data)."""
    if body is None:
        return status_model(manager.stop())
    return status_model(manager.stop(body.services, volumes=body.volumes))


@router.get("/api/sandbox/logs", response_model=SandboxLogsModel, responses=_ERRORS)
def sandbox_logs(
    manager: Manager,
    service: Annotated[str, Query(description="Service name (see GET /api/sandbox).")],
    tail: Annotated[int, Query(ge=1, le=5000, description="Number of last lines.")] = 100,
) -> SandboxLogsModel:
    """Last log lines of a service and its init containers."""
    return SandboxLogsModel(service=service, lines=manager.logs(service, tail))
