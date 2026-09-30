"""``pipelines/*.yml`` — declarative pipelines: seeds → extract → transform → checks.

Example::

    name: orders
    schedule: "0 * * * *"
    seeds: [orders]
    extract:
      - from: shop
        query: select * from public.orders
        into: raw.orders
        mode: incremental
        cursor: updated_at
        key: id
    transform:
      select: ["staging.*", "marts.sales_daily"]
    checks:
      - model: marts.sales_daily
        not_null: [day, revenue]
        unique: [day]
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from platybus.config.base import StrictModel
from platybus.config.project import NAME_PATTERN

LoadMode = Literal["full", "append", "incremental", "merge"]
Severity = Literal["error", "warn"]

#: ``schema.table`` with simple identifiers (targets of seeds and extracts).
TARGET_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$"
_COLUMN_PATTERN = r"^[A-Za-z_][A-Za-z0-9_$]*$"
_SEED_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-.]*$")

Column = Annotated[str, Field(min_length=1, max_length=128, pattern=_COLUMN_PATTERN)]


def validate_cron(expr: str) -> str:
    """Validate a 5-field crontab expression (raises ``ValueError``)."""
    from apscheduler.triggers.cron import CronTrigger

    try:
        CronTrigger.from_crontab(expr, timezone="UTC")
    except ValueError as exc:
        raise ValueError(f"invalid cron expression {expr!r}: {exc}") from None
    return expr


class SeedSpec(StrictModel):
    """A CSV file in ``seeds/`` loaded into a lake table (fully replaced each run)."""

    name: str = Field(..., description="CSV file name in seeds/ without the .csv extension.")
    into: Annotated[str, Field(pattern=TARGET_PATTERN)] | None = Field(
        None, description="Target table schema.table (default: raw.<name>)."
    )

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        value = value.removesuffix(".csv")
        if not _SEED_NAME.match(value) or ".." in value:
            raise ValueError(f"invalid seed name {value!r}")
        return value

    @property
    def target(self) -> str:
        return self.into or f"raw.{self.name.replace('-', '_').replace('.', '_')}"


class ExtractStep(StrictModel):
    """Copy data from a connection into a lake table."""

    name: str | None = Field(None, description="Step name in run history (default: into).")
    from_: str = Field(
        ...,
        alias="from",
        min_length=1,
        description="Connection name from connections.yml or an inline URL.",
    )
    query: str | None = Field(None, description="Query in the source dialect (databases).")
    table: str | None = Field(None, description="Source table schema.table (databases).")
    path: str | None = Field(
        None, description="Path/glob relative to the connection URL (stores, files, http)."
    )
    format: Literal["csv", "parquet", "json"] | None = Field(
        None, description="File format for path (default: inferred from the extension)."
    )
    into: Annotated[str, Field(pattern=TARGET_PATTERN)] = Field(
        ..., description="Target lake table schema.table."
    )
    mode: LoadMode = Field(
        "full",
        description="full = replace; append = insert all; incremental = insert rows with "
        "cursor > watermark (upsert when key is set); merge = upsert on key.",
    )
    cursor: Column | None = Field(
        None, description="Monotonic column for incremental loads (e.g. updated_at)."
    )
    key: Column | list[Column] | None = Field(
        None, description="Key column(s) for merge / incremental upserts."
    )
    retries: Annotated[int, Field(ge=0, le=10)] = Field(
        2, description="Retries with exponential backoff on failure."
    )
    timeout: Annotated[float, Field(gt=0)] | None = Field(
        None, description="Timeout in seconds for one attempt (default: none)."
    )
    options: dict[str, Any] = Field(
        default_factory=dict, description="Connector-specific read options."
    )

    @model_validator(mode="after")
    def _check_combinations(self) -> ExtractStep:
        sources = [s for s in (self.query, self.table, self.path) if s]
        if len(sources) > 1:
            raise ValueError("use only one of query, table or path")
        if self.format and not self.path:
            raise ValueError("format applies only to path")
        if self.mode == "incremental" and not self.cursor:
            raise ValueError("mode 'incremental' needs a cursor column")
        if self.mode == "merge" and not self.keys:
            raise ValueError("mode 'merge' needs a key (column or list of columns)")
        if self.mode in ("full", "append") and self.cursor:
            raise ValueError(f"cursor is only used with mode incremental or merge, not {self.mode}")
        return self

    @property
    def keys(self) -> list[str]:
        if self.key is None:
            return []
        return [self.key] if isinstance(self.key, str) else list(self.key)

    @property
    def step_name(self) -> str:
        return self.name or self.into


class TransformSpec(StrictModel):
    """Which SQL models from ``models/`` to build."""

    select: list[str] | None = Field(
        None,
        description="Selectors: 'staging.*', 'marts.sales_daily', 'name', '+name' (with "
        "upstream), 'name+' (with downstream), 'tag:x'. Default: all models.",
    )
    exclude: list[str] = Field(default_factory=list, description="Selectors to leave out.")
    full_refresh: bool = Field(False, description="Rebuild incremental models from scratch.")


class CheckSpec(StrictModel):
    """Data quality checks on a model or table; each listed column is one check."""

    name: str | None = Field(None, description="Name of the custom SQL check.")
    model: str | None = Field(
        None, description="Model or table checked: 'marts.sales_daily', 'stg_orders', 'raw.x'."
    )
    not_null: list[Column] = Field(default_factory=list, description="Columns without NULLs.")
    unique: list[Column | list[Column]] = Field(
        default_factory=list, description="Unique columns or column combinations."
    )
    accepted_values: dict[str, list[str | int | float | bool]] = Field(
        default_factory=dict, description="Column → allowed values (NULLs are not checked)."
    )
    sql: str | None = Field(
        None,
        description="Custom query returning failing rows (Jinja: ref, source, var). "
        "Passes when it returns no rows.",
    )
    severity: Severity = Field("error", description="error fails the run; warn only logs.")

    @model_validator(mode="after")
    def _check_combinations(self) -> CheckSpec:
        column_checks = bool(self.not_null or self.unique or self.accepted_values)
        if not column_checks and not self.sql:
            raise ValueError("a check needs not_null, unique, accepted_values or sql")
        if column_checks and not self.model:
            raise ValueError("not_null / unique / accepted_values need a model")
        return self


class PipelineSpec(StrictModel):
    """Root model of ``pipelines/<name>.yml``."""

    name: Annotated[str, Field(pattern=NAME_PATTERN, max_length=64)] = Field(
        ..., description="Pipeline name (used by `platybus run NAME`)."
    )
    description: str | None = Field(None, description="Free-text description.")
    schedule: str | None = Field(
        None, description="Cron expression (5 fields), e.g. '0 * * * *'. Empty = manual only."
    )
    seeds: list[SeedSpec] = Field(
        default_factory=list, description="CSV files from seeds/ (name or {name, into})."
    )
    extract: list[ExtractStep] = Field(default_factory=list, description="Extract steps.")
    transform: TransformSpec | None = Field(
        None, description="Models to build; omit to build no models."
    )
    checks: list[CheckSpec] = Field(default_factory=list, description="Data quality checks.")
    vars: dict[str, Any] = Field(
        default_factory=dict, description="Variables for var('x'), overriding platybus.yml."
    )

    @field_validator("schedule")
    @classmethod
    def _valid_schedule(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return validate_cron(value.strip())

    @field_validator("seeds", mode="before")
    @classmethod
    def _seed_shorthand(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [{"name": v} if isinstance(v, str) else v for v in value]
        return value

    @model_validator(mode="after")
    def _unique_targets(self) -> PipelineSpec:
        seen: dict[str, str] = {}
        for label, target in [
            *((f"seed {s.name}", s.target) for s in self.seeds),
            *((f"extract {e.step_name}", e.into) for e in self.extract),
        ]:
            if target.lower() in seen:
                raise ValueError(f"{label} and {seen[target.lower()]} both write {target}")
            seen[target.lower()] = label
        return self
