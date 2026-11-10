"""High-water marks of incremental extracts in ``platybus_meta.watermarks``.

Keyed by ``(pipeline, target)``. The runner reads a watermark before an extract and
commits new values only after the whole run succeeded, so a failed run re-extracts the
same window next time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import duckdb

from platybus.catalog.meta import META_SCHEMA
from platybus.engine import Engine
from platybus.errors import PipelineError
from platybus.etl.history import META_LOCK, utcnow
from platybus.etl.sql import qualified

_TYPE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_ ]*(\(\s*\d+(\s*,\s*\d+)?\s*\))?$")


@dataclass(frozen=True)
class Watermark:
    pipeline: str
    target: str
    cursor_column: str
    value: str
    value_type: str
    updated_at: datetime | None = None


def safe_type(value_type: str) -> str:
    """A DuckDB type name that is safe to splice into ``CAST(? AS <type>)``."""
    if not _TYPE_RE.match(value_type):
        raise PipelineError(f"unsupported watermark type {value_type!r}")
    return value_type


def _table(engine: Engine) -> str:
    return qualified(engine.meta_catalog, META_SCHEMA, "watermarks")


def get_watermark(engine: Engine, pipeline: str, target: str) -> Watermark | None:
    with engine.connection() as con:
        row = con.execute(
            f"SELECT pipeline, target, cursor_column, value, value_type, updated_at "
            f"FROM {_table(engine)} WHERE pipeline = ? AND target = ? "
            "ORDER BY updated_at DESC LIMIT 1",
            [pipeline, target],
        ).fetchone()
    if row is None or row[3] is None:
        return None
    return Watermark(*row)


def list_watermarks(engine: Engine, pipeline: str | None = None) -> list[Watermark]:
    params: list[Any] = []
    where = ""
    if pipeline:
        where = "WHERE pipeline = ?"
        params.append(pipeline)
    with engine.connection() as con:
        rows = con.execute(
            f"SELECT pipeline, target, cursor_column, value, value_type, updated_at "
            f"FROM {_table(engine)} {where} ORDER BY pipeline, target",
            params,
        ).fetchall()
    return [Watermark(*r) for r in rows]


def commit_watermarks(engine: Engine, marks: list[Watermark]) -> None:
    """Replace the stored watermarks for ``marks`` in one transaction."""
    if not marks:
        return
    table = _table(engine)
    now = utcnow()
    with META_LOCK, engine.connection() as con:
        try:
            con.execute("BEGIN")
            for mark in marks:
                con.execute(
                    f"DELETE FROM {table} WHERE pipeline = ? AND target = ?",
                    [mark.pipeline, mark.target],
                )
                con.execute(
                    f"INSERT INTO {table} (pipeline, target, cursor_column, value, value_type, "
                    "updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        mark.pipeline,
                        mark.target,
                        mark.cursor_column,
                        mark.value,
                        mark.value_type,
                        now,
                    ],
                )
            con.execute("COMMIT")
        except duckdb.Error as exc:
            raise PipelineError(f"cannot commit watermarks: {exc}") from None


def reset_watermarks(engine: Engine, pipeline: str, target: str | None = None) -> None:
    params: list[Any] = [pipeline]
    extra = ""
    if target:
        extra = " AND target = ?"
        params.append(target)
    with META_LOCK, engine.connection() as con:
        con.execute(f"DELETE FROM {_table(engine)} WHERE pipeline = ?{extra}", params)
