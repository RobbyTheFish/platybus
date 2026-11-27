"""``platybus.yml`` — project settings."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from platybus.config.assistant import AssistantConfig
from platybus.config.base import StrictModel

NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_\-]*$"
IDENT_PATTERN = r"^[a-z_][a-z0-9_]*$"


class ServerConfig(StrictModel):
    """HTTP server (API + web UI) settings."""

    host: str = Field("127.0.0.1", description="Interface to bind; use 0.0.0.0 inside Docker.")
    port: Annotated[int, Field(ge=1, le=65535)] = Field(8765, description="HTTP port.")
    token: str | None = Field(
        None,
        description="Bearer token required by the API (recommended in full mode). "
        "Use ${ENV} interpolation, never a literal secret.",
    )
    allowed_hosts: list[str] = Field(
        default_factory=list,
        description="Extra host names the API answers to when no token is set (the API "
        "only accepts localhost by default, which blocks DNS-rebinding attacks). "
        "Use ['*'] to accept any host.",
    )


class StorageConfig(StrictModel):
    """Object store holding lake data (Parquet), staging files and exports."""

    url: str | None = Field(
        None,
        description="External store URL, e.g. s3://bucket/prefix?endpoint=https://...&region=eu-1 "
        "or file:///abs/path. Empty = built-in store (local dir in lite, SeaweedFS in full).",
    )


class CatalogConfig(StrictModel):
    """DuckLake metadata catalog."""

    url: str | None = Field(
        None,
        description="External catalog: postgres://user:${PG_PASSWORD}@host:5432/db or "
        "sqlite:///abs/path/catalog.sqlite. Empty = built-in (SQLite in lite, Postgres in full).",
    )
    name: Annotated[str, Field(pattern=IDENT_PATTERN)] = Field(
        "lake", description="Name the lake is attached under in DuckDB."
    )


class EngineConfig(StrictModel):
    """DuckDB engine limits."""

    pool_size: Annotated[int, Field(ge=1, le=64)] = Field(
        4, description="Number of pooled DuckDB connections."
    )
    threads: Annotated[int, Field(ge=1)] | None = Field(
        None, description="DuckDB worker threads (default: number of CPUs)."
    )
    memory_limit: str | None = Field(None, description="DuckDB memory limit, e.g. '2GB'.")
    query_timeout: Annotated[float, Field(gt=0)] = Field(
        60.0, description="Default per-query timeout in seconds."
    )
    max_rows: Annotated[int, Field(ge=1)] = Field(
        10_000, description="Default maximum number of rows returned by interactive queries."
    )


class SchedulerConfig(StrictModel):
    """Built-in cron scheduler."""

    enabled: bool = Field(True, description="Run pipeline schedules inside `platybus up`.")
    timezone: str = Field("UTC", description="Time zone for cron expressions.")


class PluginsConfig(StrictModel):
    """Which installed plugins a project uses (see ``platybus plugins``)."""

    transform: str | None = Field(
        None,
        description="Transform (ELT) plugin that builds models, e.g. dbt or sql. "
        "Empty = dbt when installed, otherwise the installed one.",
    )
    dashboards: list[str] | None = Field(
        None,
        description="Dashboard providers shown in the UI, in order (e.g. [native, superset]). "
        "Empty = every installed provider.",
    )
    settings: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Per-plugin settings keyed by plugin name, e.g. superset: {url: ...}.",
    )


class PlatybusConfig(StrictModel):
    """Root model of ``platybus.yml``."""

    version: Literal[1] = Field(1, description="Config format version.")
    name: Annotated[str, Field(pattern=NAME_PATTERN, max_length=64)] = Field(
        ..., description="Project id: unique in a hub, used in API paths."
    )
    title: str | None = Field(None, max_length=120, description="Display name.")
    description: str | None = Field(None, max_length=2000, description="What it is for.")
    labels: dict[str, str] = Field(
        default_factory=dict, description="Free-form key/value labels, e.g. env: dev."
    )
    server: ServerConfig = Field(default_factory=ServerConfig)  # type: ignore[arg-type]
    storage: StorageConfig = Field(default_factory=StorageConfig)  # type: ignore[arg-type]
    catalog: CatalogConfig = Field(default_factory=CatalogConfig)  # type: ignore[arg-type]
    engine: EngineConfig = Field(default_factory=EngineConfig)  # type: ignore[arg-type]
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)  # type: ignore[arg-type]
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)  # type: ignore[arg-type]
    assistant: AssistantConfig = Field(default_factory=AssistantConfig)  # type: ignore[arg-type]
    vars: dict[str, Any] = Field(
        default_factory=dict, description="Project variables available in models as var('x')."
    )

    @model_validator(mode="before")
    @classmethod
    def _empty_sections(cls, data: Any) -> Any:
        """A section whose keys are all commented out parses as null: treat it as absent."""
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if v is not None}
        return data
