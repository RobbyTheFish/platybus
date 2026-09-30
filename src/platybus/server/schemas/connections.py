"""Models for ``/api/connections``."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ConnectionModel(BaseModel):
    name: str
    scheme: str = Field(..., description="URL scheme, e.g. postgres, s3, https.")
    url: str = Field(..., description="Connection URL with secrets masked (${ENV} kept).")
    description: str | None
    strategy: str | None = Field(
        None, description="'attach' (DuckDB reads natively) or 'read' (Python client)."
    )


class ConnectionCheckModel(BaseModel):
    name: str
    ok: bool
    message: str = Field(..., description="Result or error message (secrets masked).")
    latency_ms: float
    details: dict[str, str] = Field(default_factory=dict)


class ConnectionObjectsModel(BaseModel):
    name: str
    prefix: str
    objects: list[str] = Field(
        ..., description="Tables (schema.table) for databases, object keys for stores."
    )
