"""Transform engine adapter: exposes :class:`ModelSet` through the plugin contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from platybus.config.loader import Project
from platybus.engine import Engine
from platybus.errors import ConfigError, PlatybusError
from platybus.etl.sql import object_kind
from platybus.plugins.transform import (
    LogFn,
    ModelDetail,
    ModelInfo,
    PlannedStep,
    StepOutcome,
    TransformPlan,
)
from platybus_sqlmodels.materialize import build_model
from platybus_sqlmodels.models import Model, ModelSet, load_models


def model_info(model: Model) -> ModelInfo:
    return ModelInfo(
        name=model.name,
        schema=model.schema,
        materialized=model.materialized,
        path=model.rel_path,
        depends_on=tuple(model.depends_on),
        tags=tuple(model.tags),
        unique_key=tuple(model.unique_key),
        sources=tuple(f"{s}.{t}" for s, t in model.sources),
    )


class SqlTransformProject:
    """The SQL + Jinja models found in ``models/``."""

    def __init__(self, models: ModelSet) -> None:
        self.model_set = models

    def models(self) -> list[ModelInfo]:
        return [model_info(m) for m in self.model_set]

    def select(self, include: Sequence[str] | None, exclude: Sequence[str] = ()) -> list[ModelInfo]:
        return [model_info(m) for m in self.model_set.select(include, exclude)]

    def detail(self, engine: Engine, ref: str) -> ModelDetail:
        model = self.model_set.get(ref)
        incremental = False
        if model.materialized == "incremental":
            with engine.connection() as con:
                incremental = object_kind(con, engine.lake, model.schema, model.name) == "table"
        try:
            compiled: str | None = self.model_set.compile(
                model, lake=engine.lake, incremental=incremental
            )
            error: str | None = None
        except PlatybusError as exc:
            compiled, error = None, exc.message
        return ModelDetail(model_info(model), model.raw_sql, compiled, error)

    def plan(
        self,
        engine: Engine,
        selected: Sequence[ModelInfo],
        *,
        full_refresh: bool,
        secrets: Sequence[str],
        log: LogFn,
    ) -> TransformPlan:
        plan = TransformPlan()
        for info in selected:
            model = self.model_set.models[info.id]

            def action(model: Model = model) -> StepOutcome:
                out = build_model(
                    engine, self.model_set, model, full_refresh=full_refresh, secrets=secrets
                )
                return out.rows, out.message, "success"

            plan.steps.append(PlannedStep(info.id, "model", action))
            plan.built.add(info.id)
        return plan

    def model_id(self, ref: str) -> str | None:
        try:
            return self.model_set.resolve(ref).id
        except ConfigError as exc:
            if "ambiguous" in exc.message:
                raise
            return None

    def render_sql(self, sql: str, *, lake: str, where: str) -> str:
        return self.model_set.render_sql(sql, lake=lake, where=where)

    def sql_model_ids(self, sql: str, *, where: str) -> list[str]:
        return [m.id for m in self.model_set.sql_refs(sql, where=where)]


class SqlTransformEngine:
    name = "sql"

    def load(
        self, project: Project, variables: Mapping[str, Any] | None = None
    ) -> SqlTransformProject:
        return SqlTransformProject(load_models(project, variables))
