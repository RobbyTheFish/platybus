"""Data quality checks: ``not_null``, ``unique``, ``accepted_values`` and custom SQL.

Every check is a query returning *failing rows*; it passes when that query is empty.
Severity ``error`` fails the run (:class:`CheckFailedError`), ``warn`` only logs.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import duckdb

from platybus.config.pipelines import CheckSpec, Severity
from platybus.engine import Engine
from platybus.engine.serialize import json_value
from platybus.errors import ConfigError
from platybus.etl.models import ModelSet
from platybus.etl.sql import column_list, pipeline_error, qualified, scalar
from platybus.sqlutil import quote_ident, quote_literal

SAMPLE_ROWS = 5


@dataclass(frozen=True)
class CheckDef:
    """One concrete check expanded from a :class:`CheckSpec`."""

    name: str
    kind: str  # not_null | unique | accepted_values | sql
    severity: Severity
    model: str | None = None
    columns: tuple[str, ...] = ()
    values: tuple[Any, ...] = ()
    sql: str | None = None


@dataclass
class CheckResult:
    check: CheckDef
    passed: bool
    failing_rows: int
    sample: list[dict[str, Any]] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.passed:
            return "success"
        return "warn" if self.check.severity == "warn" else "failed"

    @property
    def message(self) -> str:
        if self.passed:
            return "passed"
        text = f"{self.failing_rows} failing row(s)"
        if self.sample:
            text += f"; e.g. {self.sample[0]}"
        return text


def expand_checks(specs: Iterable[CheckSpec]) -> list[CheckDef]:
    """One :class:`CheckDef` per column / column set / custom query."""
    result: list[CheckDef] = []
    for index, spec in enumerate(specs, start=1):
        model = spec.model
        for col in spec.not_null:
            result.append(
                CheckDef(f"not_null({model}.{col})", "not_null", spec.severity, model, (col,))
            )
        for cols in spec.unique:
            columns = (cols,) if isinstance(cols, str) else tuple(cols)
            label = columns[0] if len(columns) == 1 else f"({', '.join(columns)})"
            result.append(
                CheckDef(f"unique({model}.{label})", "unique", spec.severity, model, columns)
            )
        for col, values in spec.accepted_values.items():
            result.append(
                CheckDef(
                    f"accepted_values({model}.{col})",
                    "accepted_values",
                    spec.severity,
                    model,
                    (col,),
                    tuple(values),
                )
            )
        if spec.sql:
            name = spec.name or (f"sql({model})" if model else f"sql(#{index})")
            result.append(CheckDef(name, "sql", spec.severity, model, sql=spec.sql))
    return result


def _relation(models: ModelSet, lake: str, ref: str) -> str:
    """A check target: a model (``name`` / ``schema.name``) or any ``schema.table``."""
    try:
        model = models.resolve(ref)
        return qualified(lake, model.schema, model.name)
    except ConfigError as exc:
        if "ambiguous" in exc.message:
            raise
    schema, dot, table = ref.rpartition(".")
    if not dot:
        raise ConfigError(f"check target '{ref}' is not a model; use schema.table for tables")
    return qualified(lake, schema, table)


def _literal(value: Any) -> str:
    if isinstance(value, bool):
        return quote_literal("true" if value else "false")
    return quote_literal(str(value))


def failing_rows_sql(check: CheckDef, models: ModelSet, lake: str) -> str:
    """The query returning the failing rows of ``check``."""
    if check.sql is not None:
        return models.render_sql(check.sql, lake=lake, where=f"check {check.name}")
    if check.model is None:
        raise ConfigError(f"check {check.name} needs a model")
    rel = _relation(models, lake, check.model)
    if check.kind == "not_null":
        return f"SELECT * FROM {rel} WHERE {quote_ident(check.columns[0])} IS NULL"
    if check.kind == "unique":
        cols = column_list(check.columns)
        return f"SELECT {cols}, count(*) AS n_rows FROM {rel} GROUP BY {cols} HAVING count(*) > 1"
    if check.kind == "accepted_values":
        col = quote_ident(check.columns[0])
        allowed = ", ".join(_literal(v) for v in check.values) or "NULL"
        return (
            f"SELECT {col} AS value, count(*) AS n_rows FROM {rel} "
            f"WHERE {col} IS NOT NULL AND CAST({col} AS VARCHAR) NOT IN ({allowed}) "
            "GROUP BY 1 ORDER BY 2 DESC"
        )
    raise ConfigError(f"unknown check kind {check.kind!r}")


def run_check(
    engine: Engine, models: ModelSet, check: CheckDef, secrets: Iterable[str] = ()
) -> CheckResult:
    query = failing_rows_sql(check, models, engine.lake)
    with engine.connection() as con:
        try:
            count = int(scalar(con, f"SELECT count(*) FROM (\n{query}\n) AS _check"))
            sample: list[dict[str, Any]] = []
            if count:
                cur = con.execute(f"SELECT * FROM (\n{query}\n) AS _check LIMIT {SAMPLE_ROWS}")
                names = [d[0] for d in cur.description or []]
                sample = [
                    {n: json_value(v) for n, v in zip(names, row, strict=False)}
                    for row in cur.fetchall()
                ]
        except duckdb.Error as exc:
            raise pipeline_error(f"check {check.name} could not run", exc, secrets) from None
    return CheckResult(check=check, passed=count == 0, failing_rows=count, sample=sample)
