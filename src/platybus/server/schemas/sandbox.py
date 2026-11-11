"""Models of the sandbox API (``/api/sandbox``)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SandboxServiceModel(BaseModel):
    name: str = Field(..., description="Service name, e.g. 's3'.")
    title: str
    kind: Literal["storage", "catalog", "warehouse", "source"]
    description: str
    image: str = Field(..., description="Container image.")
    plugin: str = Field(..., description="Plugin that contributes the service ('core' = built in).")
    state: Literal["running", "starting", "exited", "missing"]
    healthy: bool = Field(
        ..., description="Running, passing its healthcheck, and initialised (seed data loaded)."
    )
    ports: list[int] = Field(..., description="Host ports, bound to 127.0.0.1.")
    endpoints: dict[str, str] = Field(
        ..., description="Connection facts to show (host, port, user, ...)."
    )
    depends_on: list[str] = Field(..., description="Services started together with this one.")


class SandboxStatusModel(BaseModel):
    available: bool = Field(..., description="Whether Docker can be used.")
    reason: str | None = Field(None, description="Why the sandbox is not available.")
    state: Literal["stopped", "starting", "running", "partial", "error"] = Field(
        ...,
        description="'partial': some services run, others do not. 'error': the last start "
        "failed or a service is broken (see `error`).",
    )
    error: str | None = None
    services: list[SandboxServiceModel]


class SandboxStartRequest(BaseModel):
    services: list[str] | None = Field(
        None, description="Services to start, with their dependencies (default: all)."
    )


class SandboxStopRequest(BaseModel):
    volumes: bool = Field(False, description="Also delete the data volumes.")


class SandboxLogsModel(BaseModel):
    service: str
    lines: list[str] = Field(..., description="Last log lines, credentials redacted.")
