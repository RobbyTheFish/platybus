"""Shared API models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str = Field(..., description="Stable machine-readable error code.")
    message: str = Field(..., description="Human-readable message (secrets masked).")


class ErrorResponse(BaseModel):
    error: ErrorBody


class HealthResponse(BaseModel):
    status: str = Field(..., description="'ok' when the server is up.")
    version: str
    hub: str = Field("", description="Hub name.")
    single: bool = Field(
        True, description="True when the server runs one project directly (no hub.yml)."
    )
    projects: list[str] = Field(default_factory=list, description="Project ids.")
    project: str = Field("", description="Default project (behind the un-scoped /api/* shortcuts).")
    mode: str = Field(..., description="'lite' or 'full'.")
    catalog: str = Field("", description="Catalog backend of the default project's primary store.")
    storage: str = Field("", description="Location of the default project's primary store.")
    auth: bool = Field(..., description="Whether the API requires a bearer token.")
