"""Sample datasets: ready-made tables to try a project with.

A dataset is contributed by a plugin (``Plugin.datasets``) as a :class:`DatasetSpec`
whose ``load`` writes tables into a schema of the project's primary store. Loaders
generate or read their data locally (no downloads) and go through the store-aware SQL
helpers, so the same dataset loads into DuckLake, Iceberg or a warehouse.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import duckdb
from pydantic import BaseModel, ValidationError

from platybus.config.loader import Project, format_validation_error
from platybus.config.project import IDENT_PATTERN
from platybus.engine import Engine
from platybus.errors import InvalidRequestError, NotFoundError, PipelineError
from platybus.stores.base import StoreBackend

_IDENT = re.compile(IDENT_PATTERN)


@dataclass(frozen=True)
class DatasetTable:
    name: str
    description: str = ""


@dataclass(frozen=True)
class DatasetContext:
    """What a dataset loader gets."""

    project: Project
    engine: Engine
    #: Target store (the project's primary store).
    store: StoreBackend
    #: Target schema; it already exists.
    schema: str
    #: Validated options (see ``DatasetSpec.options_model``).
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DatasetSpec:
    """A sample dataset."""

    key: str
    title: str
    #: Loads the tables and returns ``{table: row count}``.
    load: Callable[[DatasetContext], dict[str, int]]
    description: str = ""
    tables: tuple[DatasetTable, ...] = ()
    #: Schema the tables go to unless the caller names another one.
    default_schema: str = "samples"
    #: Pydantic model of the options (e.g. a scale factor); rendered as a form by the UI.
    options_model: type[BaseModel] | None = None
    #: Human-readable size hint, e.g. "~10k rows".
    size: str = ""


@dataclass(frozen=True)
class DatasetResult:
    dataset: str
    store: str
    schema: str
    tables: dict[str, int]
    elapsed_ms: float


def dataset_specs() -> list[DatasetSpec]:
    """Every installed sample dataset, sorted by title."""
    from platybus.plugins.registry import load_plugins

    specs = [
        spec
        for loaded in load_plugins().values()
        if loaded.plugin is not None
        for spec in loaded.plugin.datasets
    ]
    return sorted(specs, key=lambda s: s.title.lower())


def dataset_spec(key: str) -> DatasetSpec:
    for spec in dataset_specs():
        if spec.key == key:
            return spec
    known = ", ".join(s.key for s in dataset_specs()) or "none installed"
    raise NotFoundError(f"unknown dataset '{key}' (available: {known})")


def load_dataset(
    engine: Engine,
    project: Project,
    key: str,
    *,
    schema: str | None = None,
    options: Mapping[str, Any] | None = None,
) -> DatasetResult:
    """Load sample dataset ``key`` into ``schema`` of the project's primary store."""
    from platybus.etl.sql import ensure_schema

    spec = dataset_spec(key)
    target_schema = schema or spec.default_schema
    if not _IDENT.fullmatch(target_schema):
        raise InvalidRequestError(f"invalid schema name '{target_schema}'")
    opts: dict[str, Any] = dict(options or {})
    if spec.options_model is not None:
        try:
            opts = spec.options_model.model_validate(opts).model_dump()
        except ValidationError as exc:
            raise InvalidRequestError(format_validation_error(f"dataset {key}", exc)) from exc
    elif opts:
        raise InvalidRequestError(f"dataset '{key}' takes no options")
    store = engine.primary
    started = time.perf_counter()
    try:
        with engine.connection() as con:
            ensure_schema(con, store.name, target_schema)
        tables = spec.load(
            DatasetContext(
                project=project, engine=engine, store=store, schema=target_schema, options=opts
            )
        )
    except duckdb.Error as exc:
        raise PipelineError(f"dataset '{key}' failed to load: {exc}") from None
    return DatasetResult(
        dataset=key,
        store=store.name,
        schema=target_schema,
        tables=dict(tables),
        elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
    )
