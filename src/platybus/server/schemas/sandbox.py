"""Models of the sandbox API (``/api/sandbox``)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SandboxServiceModel(BaseModel):
    name: str = Field(..., description="Service name, e.g. 's3'.")
    title: str
    kind: Literal["storage", "catalog", "warehouse", "source", "bi"]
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
    on_demand: bool = Field(False, description="Started only when named; not part of 'start all'.")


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
        None,
        description="Services to start, with their dependencies (default: every service "
        "that is not on demand).",
    )


class SandboxStopRequest(BaseModel):
    services: list[str] | None = Field(
        None,
        description="Services to stop (with on-demand dependencies nothing else needs); "
        "default: the whole sandbox.",
    )
    volumes: bool = Field(False, description="Also delete the data volumes (of those services).")


class SandboxLogsModel(BaseModel):
    service: str
    lines: list[str] = Field(..., description="Last log lines, credentials redacted.")
