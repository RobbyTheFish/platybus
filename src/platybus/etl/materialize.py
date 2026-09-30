"""Seeds and model materializations (view | table | incremental)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import duckdb

from platybus.config.loader import Project
from platybus.config.pipelines import SeedSpec
from platybus.engine import Engine
from platybus.errors import ConfigError
from platybus.etl.models import Model, ModelSet
from platybus.etl.sql import (
    drop_if_kind,
    ensure_schema,
    object_kind,
    pipeline_error,
    qualified,
    result_count,
    scalar,
)
from platybus.log import get_logger
from platybus.sqlutil import quote_ident, quote_literal, split_qualified

log = get_logger(__name__)


@dataclass(frozen=True)
class Outcome:
    rows: int | None
    message: str | None = None


def load_seed(engine: Engine, project: Project, seed: SeedSpec, secrets: Iterable[str]) -> Outcome:
    """``seeds/<name>.csv`` → ``CREATE OR REPLACE TABLE <into>`` via ``read_csv_auto``."""
    path = project.seeds_dir / f"{seed.name}.csv"
    if not path.is_file():
        raise ConfigError(f"seed '{seed.name}': file seeds/{seed.name}.csv not found")
    schema, table = split_qualified(seed.target)
    lake = engine.lake
    target = qualified(lake, schema, table)
    with engine.connection() as con:
        try:
            ensure_schema(con, lake, schema)
            drop_if_kind(con, lake, schema, table, keep="table")
            con.execute(
                f"CREATE OR REPLACE TABLE {target} AS "
                f"SELECT * FROM read_csv_auto({quote_literal(path.resolve().as_posix())})"
            )
            rows = int(scalar(con, f"SELECT count(*) FROM {target}"))
        except duckdb.Error as exc:
            raise pipeline_error(f"seed '{seed.name}' failed", exc, secrets) from None
    return Outcome(rows, f"seeds/{seed.name}.csv -> {seed.target}")


def merge_statement(target: str, source_sql: str, keys: list[str]) -> str:
    """``MERGE INTO`` upsert of ``source_sql`` into ``target`` on ``keys``."""
    on = " AND ".join(f"tgt.{quote_ident(k)} = src.{quote_ident(k)}" for k in keys)
    return (
        f"MERGE INTO {target} AS tgt USING (\n{source_sql}\n) AS src ON ({on}) "
        "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
    )


def build_model(
    engine: Engine,
    models: ModelSet,
    model: Model,
    *,
    full_refresh: bool = False,
    secrets: Iterable[str] = (),
) -> Outcome:
    """Materialize one model; returns rows written (``None`` for views)."""
    lake = engine.lake
    target = qualified(lake, model.schema, model.name)
    with engine.connection() as con:
        try:
            ensure_schema(con, lake, model.schema)
            kind = object_kind(con, lake, model.schema, model.name)
            if model.materialized == "view":
                sql = models.compile(model, lake=lake)
                drop_if_kind(con, lake, model.schema, model.name, keep="view")
                con.execute(f"CREATE OR REPLACE VIEW {target} AS\n{sql}\n")
                return Outcome(None, "view")
            incremental = (
                model.materialized == "incremental" and kind == "table" and not full_refresh
            )
            sql = models.compile(model, lake=lake, incremental=incremental)
            if not incremental:
                drop_if_kind(con, lake, model.schema, model.name, keep="table")
                con.execute(f"CREATE OR REPLACE TABLE {target} AS\n{sql}\n")
                rows = int(scalar(con, f"SELECT count(*) FROM {target}"))
                note = "table" if model.materialized == "table" else "incremental (full build)"
                return Outcome(rows, note)
            if model.unique_key:
                con.execute(merge_statement(target, sql, model.unique_key))
                return Outcome(result_count(con), f"incremental merge on {model.unique_key}")
            con.execute(f"INSERT INTO {target} BY NAME SELECT * FROM (\n{sql}\n) AS src")
            return Outcome(result_count(con), "incremental insert")
        except duckdb.Error as exc:
            log.debug("model failed", model=model.id, error=str(exc))
            where = f"model {model.id} ({model.rel_path}) failed"
            raise pipeline_error(where, exc, secrets) from None
