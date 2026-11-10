"""JSON-shaped views of pipelines, runs and models.

Shared by the HTTP API (validated into ``server.schemas.pipelines`` models) and the
in-process CLI client, so both return exactly the same shapes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

import yaml

from platybus.config.loader import Project, validate_model
from platybus.config.pipelines import PipelineSpec
from platybus.engine import Engine
from platybus.errors import ConfigError, InvalidRequestError, NotFoundError, PlatybusError
from platybus.etl import history
from platybus.etl.checks import expand_checks
from platybus.etl.history import RunResult
from platybus.etl.runner import select_models
from platybus.etl.specs import PipelineFile, scan_pipelines
from platybus.plugins.registry import active_transform_name, load_transform
from platybus.plugins.transform import ModelInfo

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


def model_summary(model: ModelInfo) -> dict[str, Any]:
    return {
        "name": model.name,
        "schema": model.schema,
        "materialized": model.materialized,
        "depends_on": list(model.depends_on),
        "path": model.path,
        "tags": list(model.tags),
        "unique_key": list(model.unique_key),
        "sources": list(model.sources),
    }


def _pipeline_summary(
    item: PipelineFile,
    project: Project,
    last: dict[str, RunResult],
    next_run: NextRun | None,
) -> tuple[dict[str, Any], list[ModelInfo]]:
    spec = item.spec
    selected: list[ModelInfo] = []
    error = item.error
    if spec is not None and spec.transform is not None:
        try:
            selected = select_models(spec, load_transform(project, dict(spec.vars)))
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
        "transform": active_transform_name(project),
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
    return [model_summary(m) for m in load_transform(project).models()]


def model_detail(engine: Engine, project: Project, ref: str) -> dict[str, Any]:
    """Model by ``schema.name`` (or unique name) with raw and compiled SQL."""
    detail = load_transform(project).detail(engine, ref)
    return {
        **model_summary(detail.info),
        "sql": detail.sql,
        "compiled_sql": detail.compiled_sql,
        "compile_error": detail.compile_error,
    }


# ---------------------------------------------------------------------- editing
_PIPELINE_HEADER = "# Pipeline saved from the Platybus UI/API. Safe to edit by hand.\n"


def save_pipeline(project: Project, name: str, spec: dict[str, Any]) -> PipelineSpec:
    """Validate ``spec`` and write it to ``pipelines/<name>.yml``."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise InvalidRequestError(
            f"invalid pipeline name '{name}': use lowercase letters, digits and underscores"
        )
    data = {"name": name, **{k: v for k, v in spec.items() if k != "name"}}
    if spec.get("name") not in (None, name):
        raise InvalidRequestError(f"spec name '{spec.get('name')}' does not match '{name}'")
    parsed = validate_model(PipelineSpec, data, source=f"pipeline {name}")
    project.pipelines_dir.mkdir(parents=True, exist_ok=True)
    for item in scan_pipelines(project):
        if item.name == name and item.path.stem != name:
            raise InvalidRequestError(
                f"pipeline '{name}' is defined in {item.path.name}; edit that file instead"
            )
    path = project.pipelines_dir / f"{name}.yml"
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(_PIPELINE_HEADER + body, encoding="utf-8")
    tmp.replace(path)
    return parsed


def delete_pipeline(project: Project, name: str) -> None:
    for item in scan_pipelines(project):
        if item.name == name:
            item.path.unlink()
            return
    raise NotFoundError(f"pipeline '{name}' not found in pipelines/")
