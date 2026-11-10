"""Models for ``/api/pipelines``, ``/api/runs`` and ``/api/models``."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RunStatusLiteral = Literal["queued", "running", "success", "failed"]
TriggerLiteral = Literal["manual", "schedule", "api", "cli"]


class RunSummary(BaseModel):
    run_id: str
    pipeline: str
    trigger: TriggerLiteral
    status: RunStatusLiteral
    started_at: datetime
    finished_at: datetime | None
    duration_ms: float | None
    error: str | None = Field(None, description="Error message (secrets masked).")


class RunStep(BaseModel):
    name: str
    kind: Literal["seed", "extract", "model", "check"]
    status: Literal["success", "failed", "skipped", "warn"]
    rows: int | None = Field(None, description="Rows written; failing rows for checks.")
    duration_ms: float
    message: str | None


class RunDetail(RunSummary):
    select: list[str] | None = Field(None, description="Model selectors of this run.")
    full_refresh: bool = False
    steps: list[RunStep]
    log: str


class StepCounts(BaseModel):
    seeds: int
    extract: int
    models: int
    checks: int


class PipelineSummary(BaseModel):
    name: str
    description: str | None
    schedule: str | None = Field(None, description="Cron expression.")
    next_run_at: datetime | None
    last_run: RunSummary | None
    steps: StepCounts
    path: str = Field(..., description="Pipeline file relative to the project root.")
    error: str | None = Field(None, description="Why the spec is invalid (if it is).")
    transform: str | None = Field(None, description="Transform plugin that builds the models.")


class ModelSummary(BaseModel):
    name: str
    schema_name: str = Field(..., alias="schema", serialization_alias="schema")
    materialized: Literal["view", "table", "incremental"]
    depends_on: list[str] = Field(..., description="Upstream models as schema.name.")
    path: str
    tags: list[str]
    unique_key: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list, description="source() tables.")

    model_config = ConfigDict(populate_by_name=True)


class ModelDetail(ModelSummary):
    sql: str = Field(..., description="Raw model SQL (Jinja).")
    compiled_sql: str | None = Field(None, description="Rendered DuckDB SQL.")
    compile_error: str | None = None


class PipelineDetail(PipelineSummary):
    spec: dict[str, Any] | None = Field(None, description="The parsed pipeline YAML.")
    models: list[ModelSummary]


class RunRequest(BaseModel):
    select: list[str] | None = Field(
        None, description="Model selectors overriding the pipeline's transform.select."
    )
    full_refresh: bool = Field(False, description="Rebuild incremental models/extracts.")
    trigger: Literal["manual", "api", "cli"] = Field(
        "manual", description="Recorded in run history."
    )

    model_config = ConfigDict(extra="forbid")


class RunQueued(BaseModel):
    run_id: str
    pipeline: str
    status: Literal["queued"] = "queued"


class PipelineWrite(BaseModel):
    spec: dict[str, Any] = Field(
        ..., description="Pipeline spec as in pipelines/<name>.yml (the `name` key is optional)."
    )
