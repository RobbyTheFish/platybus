"""Transform (ELT) engine contract: who builds the models of a pipeline.

The pipeline runner owns seeds, extracts, watermarks, run history and the generic
``checks:`` of a pipeline. Building models is delegated to the active transform plugin
(``dbt`` by default, or the lightweight built-in-style ``sql`` engine).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from platybus.config.loader import Project
from platybus.engine import Engine
from platybus.errors import ConfigError

#: ``(rows, message, status)`` of one finished step; status ``success | warn | failed``.
StepOutcome = tuple[int | None, str | None, str]
LogFn = Callable[[str, str], None]


@dataclass(frozen=True)
class ModelInfo:
    """A model as shown by ``/api/models`` and ``platybus pipelines``."""

    name: str
    schema: str
    materialized: str
    path: str
    depends_on: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    unique_key: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        return f"{self.schema}.{self.name}"


@dataclass(frozen=True)
class ModelDetail:
    info: ModelInfo
    sql: str
    compiled_sql: str | None = None
    compile_error: str | None = None


@dataclass
class PlannedStep:
    """One unit of work the runner executes and records (a model or an engine-level test)."""

    name: str
    kind: Literal["model", "check"]
    action: Callable[[], StepOutcome]


@dataclass
class TransformPlan:
    steps: list[PlannedStep] = field(default_factory=list)
    #: Ids (``schema.name``) of the models this plan builds.
    built: set[str] = field(default_factory=set)
    #: Called once after the last step or on failure (stop subprocesses, free resources).
    close: Callable[[], None] = lambda: None


class TransformProject(Protocol):
    """The models of one project, parsed once per run or request."""

    def models(self) -> list[ModelInfo]:
        """All models in execution (topological) order."""
        ...

    def select(self, include: Sequence[str] | None, exclude: Sequence[str] = ()) -> list[ModelInfo]:
        """Models matching the selectors (``staging.*``, ``+name``, ``name+``, ``tag:x``)."""
        ...

    def detail(self, engine: Engine, ref: str) -> ModelDetail:
        """One model by ``schema.name`` or unique name, with raw and compiled SQL."""
        ...

    def plan(
        self,
        engine: Engine,
        selected: Sequence[ModelInfo],
        *,
        full_refresh: bool,
        secrets: Sequence[str],
        log: LogFn,
    ) -> TransformPlan:
        """Steps that build ``selected`` (in order)."""
        ...

    def model_id(self, ref: str) -> str | None:
        """``schema.name`` of the model ``ref`` names, ``None`` if it is not a model.

        Raises :class:`ConfigError` when ``ref`` is ambiguous.
        """
        ...

    def render_sql(self, sql: str, *, lake: str, where: str) -> str:
        """Render engine-specific templating (``ref()``, ``source()``) in a check query."""
        ...

    def sql_model_ids(self, sql: str, *, where: str) -> list[str]:
        """Ids of the models a templated query refers to."""
        ...


class TransformEngine(Protocol):
    name: str

    def load(
        self, project: Project, variables: Mapping[str, Any] | None = None
    ) -> TransformProject: ...


class NoTransform:
    """Stand-in when no transform plugin is installed: pipelines without models still run."""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def models(self) -> list[ModelInfo]:
        return []

    def select(self, include: Sequence[str] | None, exclude: Sequence[str] = ()) -> list[ModelInfo]:
        if include:
            raise ConfigError(self.reason)
        return []

    def detail(self, engine: Engine, ref: str) -> ModelDetail:
        raise ConfigError(self.reason)

    def plan(
        self,
        engine: Engine,
        selected: Sequence[ModelInfo],
        *,
        full_refresh: bool,
        secrets: Sequence[str],
        log: LogFn,
    ) -> TransformPlan:
        return TransformPlan()

    def model_id(self, ref: str) -> str | None:
        return None

    def render_sql(self, sql: str, *, lake: str, where: str) -> str:
        if "{{" in sql or "{%" in sql:
            raise ConfigError(f"{where}: templated SQL needs a transform plugin ({self.reason})")
        return sql

    def sql_model_ids(self, sql: str, *, where: str) -> list[str]:
        return []
