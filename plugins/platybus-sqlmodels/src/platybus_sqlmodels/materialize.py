"""Model materializations: view | table | incremental."""

from __future__ import annotations

from collections.abc import Iterable

import duckdb

from platybus.engine import Engine
from platybus.etl.seeds import Outcome
from platybus.etl.sql import (
    create_table_as,
    create_view,
    drop_if_kind,
    ensure_schema,
    object_kind,
    pipeline_error,
    qualified,
    result_count,
    scalar,
    upsert,
)
from platybus.log import get_logger
from platybus_sqlmodels.models import Model, ModelSet

log = get_logger(__name__)


def build_model(
    engine: Engine,
    models: ModelSet,
    model: Model,
    *,
    full_refresh: bool = False,
    secrets: Iterable[str] = (),
) -> Outcome:
    """Materialize one model in the primary store; returns rows written (``None`` for views).

    The statements adapt to the store: without view support a ``view`` model becomes a
    table, and ``CREATE OR REPLACE`` / ``MERGE`` fall back to equivalents.
    """
    store = engine.primary
    lake = store.name
    target = qualified(lake, model.schema, model.name)
    with engine.connection() as con:
        try:
            ensure_schema(con, lake, model.schema)
            kind = object_kind(con, lake, model.schema, model.name)
            materialized = model.materialized
            if materialized == "view":
                sql = models.compile(model, lake=lake)
                if store.capabilities.views:
                    drop_if_kind(con, lake, model.schema, model.name, keep="view")
                    create_view(con, store, model.schema, model.name, sql)
                    return Outcome(None, "view")
                create_table_as(con, store, model.schema, model.name, sql)
                rows = int(scalar(con, f"SELECT count(*) FROM {target}"))
                return Outcome(rows, f"table ({store.type} stores have no views)")
            incremental = materialized == "incremental" and kind == "table" and not full_refresh
            sql = models.compile(model, lake=lake, incremental=incremental)
            if not incremental:
                drop_if_kind(con, lake, model.schema, model.name, keep="table")
                create_table_as(con, store, model.schema, model.name, sql)
                rows = int(scalar(con, f"SELECT count(*) FROM {target}"))
                note = "table" if materialized == "table" else "incremental (full build)"
                return Outcome(rows, note)
            if model.unique_key:
                upsert(con, store, model.schema, model.name, sql, model.unique_key)
                return Outcome(result_count(con), f"incremental merge on {model.unique_key}")
            con.execute(f"INSERT INTO {target} BY NAME SELECT * FROM (\n{sql}\n) AS src")
            return Outcome(result_count(con), "incremental insert")
        except duckdb.Error as exc:
            log.debug("model failed", model=model.id, error=str(exc))
            where = f"model {model.id} ({model.rel_path}) failed"
            raise pipeline_error(where, exc, secrets) from None
