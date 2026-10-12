"""Models for ``/api/connections``."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator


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


class ConnectionCreate(BaseModel):
    """Add a connection either from a connector form or from a raw URL."""

    name: str = Field(..., pattern=r"^[a-z_][a-z0-9_]*$", max_length=63)
    connector: str | None = Field(
        None, description="Connector key from GET /api/connectors (with `values`)."
    )
    values: dict[str, Any] | None = Field(
        None, description="Form values; secret fields are stored in .env, not in YAML."
    )
    url: str | None = Field(None, description="Raw URL instead of a form; use ${ENV} for secrets.")
    description: str | None = None
    replace: bool = Field(False, description="Overwrite an existing connection.")
    test: bool = Field(True, description="Check the connection after saving.")

    @model_validator(mode="after")
    def _one_source(self) -> ConnectionCreate:
        if (self.url is None) == (self.connector is None):
            raise ValueError("pass either `url` or `connector` with `values`")
        return self


class ConnectionCreated(BaseModel):
    connection: ConnectionModel
    replaced: bool
    warnings: list[str] = Field(default_factory=list)
    check: ConnectionCheckModel | None = Field(
        None, description="Result of the reachability check (when `test` was set)."
    )
