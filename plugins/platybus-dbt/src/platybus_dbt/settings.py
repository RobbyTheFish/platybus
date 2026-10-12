"""``plugins.settings.dbt`` in ``platybus.yml``."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from platybus.config.base import StrictModel
from platybus.config.loader import Project, validate_model


class DbtSettings(StrictModel):
    """Settings of the dbt transform plugin."""

    threads: Annotated[int, Field(ge=1, le=64)] = Field(
        1,
        description="dbt threads (models built in parallel). DuckDB already parallelises "
        "every query; raise it for many small models.",
    )
    tests: bool = Field(
        True,
        description="Run the dbt tests attached to the selected models as check steps of a "
        "pipeline run (dbt build). Off = dbt run, tests are ignored.",
    )
    target_path: str | None = Field(
        None,
        description="Directory for dbt artifacts (manifest, compiled SQL), relative to the "
        "project root. Default: .platybus/dbt/target.",
    )
    extra_args: list[str] = Field(
        default_factory=list,
        description="Extra command-line arguments appended to dbt build/run, e.g. ['--fail-fast'].",
    )
    keep_alive: Annotated[int, Field(ge=0)] = Field(
        300,
        description="Seconds an idle dbt worker process is kept for the next command "
        "(saves dbt's start-up time). 0 = a fresh process for every command.",
    )


def load_settings(project: Project) -> DbtSettings:
    raw = project.config.plugins.settings.get("dbt") or {}
    return validate_model(DbtSettings, dict(raw), source="platybus.yml: plugins.settings.dbt")
