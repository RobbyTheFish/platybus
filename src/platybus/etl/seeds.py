"""Seeds: CSV files from ``seeds/`` loaded as lake tables."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import duckdb

from platybus.config.loader import Project
from platybus.config.pipelines import SeedSpec
from platybus.engine import Engine
from platybus.errors import ConfigError
from platybus.etl.sql import (
    create_table_as,
    drop_if_kind,
    ensure_schema,
    pipeline_error,
    qualified,
    scalar,
)
from platybus.sqlutil import quote_literal, split_qualified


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
            source = quote_literal(path.resolve().as_posix())
            create_table_as(
                con, engine.primary, schema, table, f"SELECT * FROM read_csv_auto({source})"
            )
            rows = int(scalar(con, f"SELECT count(*) FROM {target}"))
        except duckdb.Error as exc:
            raise pipeline_error(f"seed '{seed.name}' failed", exc, secrets) from None
    return Outcome(rows, f"seeds/{seed.name}.csv -> {seed.target}")
