"""Extract steps: connection → staged rows → lake table using a load mode.

Flow for one step:

1. resolve the connector (connection name or inline URL);
2. *attach* strategy: ``engine.attach_connector`` + ``connector.source_sql(request)``;
   *read* strategy: ``connector.read(con, request)`` registered as an Arrow scan;
3. stage the rows into a connection-local temp table (applying the watermark filter
   defensively even when the connector already pushed it down);
4. load the stage into the target: ``full`` = CREATE OR REPLACE, ``append`` = INSERT,
   ``incremental`` = INSERT (or MERGE when ``key`` is set), ``merge`` = MERGE INTO on key.

The target table is created from the stage on the first run. New watermarks are
returned to the runner, which commits them only after the whole run succeeded.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import duckdb

from platybus.config.loader import Project
from platybus.config.pipelines import ExtractStep
from platybus.config.secrets import redact
from platybus.connectors.base import Connector, CursorFilter, ReadRequest
from platybus.connectors.registry import resolve_connector
from platybus.engine import Engine
from platybus.errors import ConfigError, NotFoundError, PipelineError, PlatybusError
from platybus.etl.sql import (
    create_table_as,
    drop_if_kind,
    ensure_schema,
    object_kind,
    qualified,
    scalar,
    statement_timeout,
    upsert,
)
from platybus.etl.watermarks import Watermark, get_watermark, safe_type
from platybus.log import get_logger
from platybus.sqlutil import quote_ident, quote_qualified, split_qualified
from platybus.stores.base import StoreBackend

log = get_logger(__name__)

#: Backoff between retries: BACKOFF_BASE * 2**attempt seconds, capped at BACKOFF_MAX.
BACKOFF_BASE = 1.0
BACKOFF_MAX = 30.0
#: Errors that are not worth retrying (bad config, unknown connection).
_NO_RETRY = (ConfigError, NotFoundError)


@dataclass(frozen=True)
class ExtractOutcome:
    rows: int
    message: str
    watermark: Watermark | None = None


def _cursor_value(mark: Watermark | None) -> Any:
    return None if mark is None else mark.value


def _stage(
    con: duckdb.DuckDBPyConnection,
    engine: Engine,
    connector: Connector,
    request: ReadRequest,
    stage: str,
    cursor: str | None,
    mark: Watermark | None,
) -> None:
    """Materialize the source rows into the temp table ``stage``."""
    where = ""
    params: list[Any] = []
    if cursor and mark is not None:
        where = f" WHERE {quote_ident(cursor)} > CAST(? AS {safe_type(mark.value_type)})"
        params.append(mark.value)
    stage_ref = quote_qualified("temp", "main", stage)
    if connector.strategy == "read":
        view = f"{stage}_arrow"
        reader = connector.read(con, request)
        con.register(view, reader)
        try:
            con.execute(
                f"CREATE TEMP TABLE {stage_ref} AS SELECT * FROM {quote_ident(view)}{where}",
                params,
            )
        finally:
            con.unregister(view)
        return
    engine.attach_connector(connector)
    source_sql = connector.source_sql(request)
    con.execute(
        f"CREATE TEMP TABLE {stage_ref} AS SELECT * FROM (\n{source_sql}\n) AS _src{where}",
        params,
    )


def _load(
    con: duckdb.DuckDBPyConnection,
    store: StoreBackend,
    step: ExtractStep,
    stage: str,
    exists: bool,
) -> str:
    """Write the staged rows into the target; returns a short description."""
    schema, table = split_qualified(step.into)
    target = qualified(store.name, schema, table)
    stage_ref = quote_qualified("temp", "main", stage)
    if step.mode == "full" or not exists:
        create_table_as(con, store, schema, table, f"SELECT * FROM {stage_ref}")
        return "replaced" if step.mode == "full" else "created"
    if step.keys:  # merge, or incremental with key = upsert
        upsert(con, store, schema, table, f"SELECT * FROM {stage_ref}", step.keys)
        return f"merged on {', '.join(step.keys)}"
    con.execute(f"INSERT INTO {target} BY NAME SELECT * FROM {stage_ref}")
    return "appended"


def run_extract_once(
    engine: Engine,
    project: Project,
    pipeline: str,
    step: ExtractStep,
    *,
    full_refresh: bool = False,
    connector_factory: Callable[[Project, str], Connector] = resolve_connector,
) -> ExtractOutcome:
    """One attempt of an extract step (no retries)."""
    connector = connector_factory(project, step.from_)
    secrets = [*project.secret_values(), *connector.url.secrets()]
    lake = engine.lake
    schema, table = split_qualified(step.into)
    stage = f"_platybus_stage_{uuid.uuid4().hex[:12]}"
    stored: Watermark | None = None
    if step.cursor and not full_refresh:
        stored = get_watermark(engine, pipeline, step.into)
        if stored is not None and stored.cursor_column != step.cursor:
            stored = None  # cursor column changed: reload the full window

    with engine.connection() as con:
        try:
            ensure_schema(con, lake, schema)
            drop_if_kind(con, lake, schema, table, keep="table")
            exists = object_kind(con, lake, schema, table) == "table"
            # A missing target means a first (or re-)load: ignore the stored watermark.
            mark = stored if exists else None
            request = ReadRequest(
                query=step.query,
                table=step.table,
                path=step.path,
                format=step.format,
                cursor=CursorFilter(step.cursor, _cursor_value(mark)) if step.cursor else None,
                options=dict(step.options),
            )
            with statement_timeout(con, step.timeout):
                _stage(con, engine, connector, request, stage, step.cursor, mark)
                stage_ref = quote_qualified("temp", "main", stage)
                rows = int(scalar(con, f"SELECT count(*) FROM {stage_ref}"))
                new_mark: Watermark | None = None
                if step.cursor and rows:
                    cur = quote_ident(step.cursor)
                    row = con.execute(
                        f"SELECT CAST(max({cur}) AS VARCHAR), typeof(max({cur})) FROM {stage_ref}"
                    ).fetchone()
                    if row is not None and row[0] is not None:
                        new_mark = Watermark(
                            pipeline=pipeline,
                            target=step.into,
                            cursor_column=step.cursor,
                            value=str(row[0]),
                            value_type=safe_type(str(row[1])),
                        )
                # --full-refresh rebuilds the target from this (unfiltered) extract.
                action = _load(con, engine.primary, step, stage, exists and not full_refresh)
        except duckdb.Error as exc:
            raise PipelineError(
                f"extract into {step.into} from {connector.url.masked} failed: "
                f"{redact(str(exc), secrets)}"
            ) from None
        finally:
            try:
                con.execute(f"DROP TABLE IF EXISTS {quote_qualified('temp', 'main', stage)}")
            except duckdb.Error:  # pragma: no cover - connection already broken
                log.debug("cannot drop stage table", stage=stage)

    window = f" (cursor > {mark.value})" if mark is not None else ""
    message = f"{rows} row(s) from {connector.name}{window}, {action} {step.into}"
    return ExtractOutcome(rows=rows, message=message, watermark=new_mark)


def run_extract(
    engine: Engine,
    project: Project,
    pipeline: str,
    step: ExtractStep,
    *,
    full_refresh: bool = False,
    on_retry: Callable[[int, PlatybusError], None] | None = None,
    connector_factory: Callable[[Project, str], Connector] = resolve_connector,
) -> ExtractOutcome:
    """Run an extract step with ``step.retries`` retries and exponential backoff."""
    attempt = 0
    while True:
        try:
            return run_extract_once(
                engine,
                project,
                pipeline,
                step,
                full_refresh=full_refresh,
                connector_factory=connector_factory,
            )
        except _NO_RETRY:
            raise
        except PlatybusError as exc:
            if attempt >= step.retries:
                raise
            delay = min(BACKOFF_BASE * (2**attempt), BACKOFF_MAX)
            attempt += 1
            log.warning("extract failed, retrying", target=step.into, attempt=attempt, delay=delay)
            if on_retry is not None:
                on_retry(attempt, exc)
            time.sleep(delay)
