"""Shared API models."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str = Field(..., description="Stable machine-readable error code.")
    message: str = Field(..., description="Human-readable message (secrets masked).")


class ErrorResponse(BaseModel):
    error: ErrorBody


class HealthResponse(BaseModel):
    status: str = Field(..., description="'ok' when the engine is attached.")
    version: str
    project: str
    mode: str = Field(..., description="'lite' or 'full'.")
    catalog: str = Field(..., description="Catalog backend: sqlite or postgres.")
    storage: str = Field(..., description="Object store root URI.")
    auth: bool = Field(..., description="Whether the API requires a bearer token.")
