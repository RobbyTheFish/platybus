"""JSON-shaped views of pipelines, runs and models.

Shared by the HTTP API (validated into ``server.schemas.pipelines`` models) and the
in-process CLI client, so both return exactly the same shapes.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from platybus.config.loader import Project
from platybus.engine import Engine
from platybus.errors import ConfigError, NotFoundError, PlatybusError
from platybus.etl import history
from platybus.etl.checks import expand_checks
from platybus.etl.history import RunResult
from platybus.etl.models import Model, load_models
from platybus.etl.runner import select_models
from platybus.etl.specs import PipelineFile, scan_pipelines
from platybus.etl.sql import object_kind

NextRun = Callable[[str], datetime | None]


def cron_next_run(project: Project) -> NextRun | None:
    """Predicted next fire time from ``schedule:`` (no scheduler needed; CLI display)."""
    cfg = project.config.scheduler
    if not cfg.enabled:
        return None
    from apscheduler.triggers.cron import CronTrigger

    from platybus.etl.history import utcnow
    from platybus.etl.specs import load_pipeline

    def _next(name: str) -> datetime | None:
        try:
            spec = load_pipeline(project, name)
            if not spec.schedule:
                return None
            trigger = CronTrigger.from_crontab(spec.schedule, timezone=cfg.timezone)
            when: datetime | None = trigger.get_next_fire_time(None, utcnow())
        except (PlatybusError, ValueError):
            return None
        return when

    return _next


def run_summary(run: RunResult) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "pipeline": run.pipeline,
        "trigger": run.trigger,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_ms": run.duration_ms,
        "error": run.error,
    }


def run_detail(run: RunResult) -> dict[str, Any]:
    return {
        **run_summary(run),
        "select": run.select,
        "full_refresh": run.full_refresh,
        "steps": [s.to_dict() for s in run.steps],
        "log": run.log,
    }


def model_summary(model: Model) -> dict[str, Any]:
    return {
        "name": model.name,
        "schema": model.schema,
        "materialized": model.materialized,
        "depends_on": list(model.depends_on),
        "path": model.rel_path,
        "tags": list(model.tags),
        "unique_key": list(model.unique_key),
        "sources": [f"{s}.{t}" for s, t in model.sources],
    }


def _pipeline_summary(
    item: PipelineFile,
    project: Project,
    last: dict[str, RunResult],
    next_run: NextRun | None,
) -> tuple[dict[str, Any], list[Model]]:
    spec = item.spec
    selected: list[Model] = []
    error = item.error
    if spec is not None and spec.transform is not None:
        try:
            selected = select_models(spec, load_models(project, spec.vars))
        except ConfigError as exc:
            error = exc.message
    last_run = last.get(item.name)
    summary = {
        "name": item.name,
        "description": spec.description if spec else None,
        "schedule": spec.schedule if spec else None,
        "next_run_at": next_run(item.name) if (next_run and spec and spec.schedule) else None,
        "last_run": run_summary(last_run) if last_run else None,
        "steps": {
            "seeds": len(spec.seeds) if spec else 0,
            "extract": len(spec.extract) if spec else 0,
            "models": len(selected),
            "checks": len(expand_checks(spec.checks)) if spec else 0,
        },
        "path": item.path.relative_to(project.root).as_posix(),
        "error": error,
    }
    return summary, selected


def list_pipeline_summaries(
    engine: Engine, project: Project, next_run: NextRun | None = None
) -> list[dict[str, Any]]:
    last = history.last_runs(engine)
    items = sorted(scan_pipelines(project), key=lambda p: p.name)
    return [_pipeline_summary(item, project, last, next_run)[0] for item in items]


def pipeline_detail(
    engine: Engine, project: Project, name: str, next_run: NextRun | None = None
) -> dict[str, Any]:
    for item in scan_pipelines(project):
        if item.name != name:
            continue
        last = history.last_runs(engine)
        summary, selected = _pipeline_summary(item, project, last, next_run)
        spec = item.spec
        return {
            **summary,
            "spec": spec.model_dump(mode="json", by_alias=True, exclude_none=True)
            if spec
            else None,
            "models": [model_summary(m) for m in selected],
        }
    raise NotFoundError(f"pipeline '{name}' not found in pipelines/")


def list_model_summaries(project: Project) -> list[dict[str, Any]]:
    return [model_summary(m) for m in load_models(project)]


def model_detail(engine: Engine, project: Project, ref: str) -> dict[str, Any]:
    """Model by ``schema.name`` (or unique name) with raw and compiled SQL."""
    models = load_models(project)
    model = models.get(ref)
    incremental = False
    if model.materialized == "incremental":
        with engine.connection() as con:
            incremental = object_kind(con, engine.lake, model.schema, model.name) == "table"
    try:
        compiled: str | None = models.compile(model, lake=engine.lake, incremental=incremental)
        compile_error: str | None = None
    except PlatybusError as exc:
        compiled, compile_error = None, exc.message
    return {
        **model_summary(model),
        "sql": model.raw_sql,
        "compiled_sql": compiled,
        "compile_error": compile_error,
    }
