"""The connector inside the platform: extracts into the lake, listing, ``platybus sql``."""

from __future__ import annotations

import re
import textwrap
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pytest

from platybus.config import load_project
from platybus.connectors import manage
from platybus.engine import Engine
from platybus.errors import ConnectorError
from platybus.etl import run_pipeline
from platybus.etl.watermarks import get_watermark

CONNECTIONS = "ch: clickhouse://reader:${CH_TEST_PASSWORD}@ch.internal:8123/shop\n"
START = datetime(2024, 1, 1, 10, 0, tzinfo=UTC)
#: ``... WHERE `updated_at` > toDateTime('2024-01-01 12:00:00', 'UTC')``
_PUSHDOWN = re.compile(r"WHERE `updated_at` > toDateTime\('([^']+)', 'UTC'\)")


def events(count: int) -> pa.Table:
    """What ClickHouse returns for the cast projection: timestamptz, strings, dates."""
    return pa.table(
        {
            "id": pa.array(range(1, count + 1), pa.uint64()),
            "uid": [f"00000000-0000-0000-0000-{i:012d}" for i in range(1, count + 1)],
            "day": [date(2024, 1, 1) + timedelta(days=i) for i in range(count)],
            "updated_at": pa.array(
                [START + timedelta(hours=i) for i in range(count)], pa.timestamp("s", tz="UTC")
            ),
        }
    )


@pytest.fixture
def source(driver: Any) -> Any:
    """A fake ClickHouse table ``shop.events`` that honours the pushed-down cursor."""
    driver.columns = [
        ("id", "UInt64"),
        ("uid", "UUID"),
        ("day", "Date"),
        ("updated_at", "DateTime"),
    ]
    driver.rows = 3

    def respond(sql: str) -> pa.Table:
        table = events(driver.rows)
        pushed = _PUSHDOWN.search(sql)
        if pushed:
            mark = datetime.fromisoformat(pushed.group(1)).replace(tzinfo=UTC)
            table = table.filter(pc.greater(table["updated_at"], pa.scalar(mark)))
        return table

    driver.respond = respond
    return driver


def write(project_dir: Path, rel: str, text: str) -> None:
    path = project_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


@pytest.fixture
def setup(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CH_TEST_PASSWORD", "s3cr3t-pass")
    write(project_dir, "connections.yml", CONNECTIONS)
    write(
        project_dir,
        "pipelines/ch.yml",
        """
        name: ch
        extract:
          - {from: ch, table: events, into: raw.ch_events, mode: full, retries: 0}
          - from: ch
            query: select * from shop.events
            into: raw.ch_events_inc
            mode: incremental
            cursor: updated_at
            retries: 0
            options: {max_execution_time: 60}
        """,
    )


def scalar(engine: Engine, sql: str) -> Any:
    return engine.execute(sql).scalar()


def test_full_and_incremental_extract(
    setup: None, source: Any, project_dir: Path, engine: Engine
) -> None:
    project = load_project(project_dir)
    first = run_pipeline(engine, project, "ch")
    assert first.ok, first.error
    assert [s.rows for s in first.steps] == [3, 3]
    assert scalar(engine, "select count(*) from raw.ch_events") == 3
    described = engine.execute("describe raw.ch_events_inc").rows()
    assert [(r[0], r[1]) for r in described] == [
        ("id", "UBIGINT"),
        ("uid", "VARCHAR"),
        ("day", "DATE"),
        ("updated_at", "TIMESTAMP WITH TIME ZONE"),
    ]
    mark = get_watermark(engine, "ch", "raw.ch_events_inc")
    assert mark is not None
    assert (mark.value, mark.value_type) == ("2024-01-01 12:00:00+00", "TIMESTAMP WITH TIME ZONE")
    # first run: no watermark yet, so no pushdown; the table read is in the URL database
    assert "SELECT * FROM `shop`.`events`" in source.queries[1]
    assert not any(_PUSHDOWN.search(q) for q in source.queries)
    assert source.settings == [None, {"max_execution_time": 60}]
    assert all(c.closed for c in source.clients)

    # nothing new: the watermark is pushed down to ClickHouse as a UTC instant
    again = run_pipeline(engine, project, "ch")
    assert [s.rows for s in again.steps] == [3, 0]
    assert "WHERE `updated_at` > toDateTime('2024-01-01 12:00:00', 'UTC')" in source.queries[-1]

    source.rows = 5
    third = run_pipeline(engine, project, "ch")
    assert third.ok, third.error
    assert [s.rows for s in third.steps] == [5, 2]
    assert engine.execute(
        "select count(*), count(distinct id), max(id) from raw.ch_events_inc"
    ).rows() == [(5, 5, 5)]
    mark = get_watermark(engine, "ch", "raw.ch_events_inc")
    assert mark is not None and mark.value == "2024-01-01 14:00:00+00"

    refreshed = run_pipeline(engine, project, "ch", full_refresh=True)
    assert [s.rows for s in refreshed.steps] == [5, 5]
    assert scalar(engine, "select count(*) from raw.ch_events_inc") == 5
    assert all(c.closed for c in source.clients)


def test_extract_failure_is_reported_without_secrets(
    setup: None, source: Any, project_dir: Path, engine: Engine
) -> None:
    def fail(sql: str) -> pa.Table:
        raise RuntimeError("Code: 60. DB::Exception: Unknown table (password s3cr3t-pass)")

    source.respond = fail
    run = run_pipeline(engine, load_project(project_dir), "ch")
    assert not run.ok
    assert run.error is not None and "Unknown table" in run.error
    assert "s3cr3t-pass" not in run.error
    assert "s3cr3t-pass" not in "\n".join(run.log_lines)


def test_list_objects_and_check_through_the_service(
    setup: None, source: Any, project_dir: Path, engine: Engine
) -> None:
    project = load_project(project_dir)
    source.tables = ["shop.events", "shop.orders"]
    # Regression: read-strategy connectors are not attached before listing.
    assert manage.list_objects(project, engine, "ch") == ["shop.events", "shop.orders"]
    assert manage.list_objects(project, engine, "ch", "shop.o") == ["shop.orders"]
    check = manage.test_connection(project, engine, "ch")
    assert check.ok and check.details["database"] == "shop"
    info = manage.get_connection(project, "ch")
    assert info.strategy == "read" and "s3cr3t-pass" not in info.url


def test_sql_referencing_the_connection_explains_what_to_do(
    setup: None, source: Any, project_dir: Path
) -> None:
    with Engine.open(load_project(project_dir)) as engine:
        for sql in ("select * from ch.shop.events", "select count(*) from ch.events"):
            with pytest.raises(
                ConnectorError, match=r"cannot be queried as ch\.<database>\.<table>"
            ):
                engine.execute(sql)
        assert source.clients == []  # no network round trip for the explanation
        # unrelated queries and lake tables are unaffected
        assert engine.execute("select 'ch.events' as s").scalar() == "ch.events"
        # ... also a lake schema that happens to be named like the connection
        with engine.connection() as con:
            con.execute("create schema ch")
            con.execute("create table ch.events as select 1 as id")
        assert engine.execute("select count(*) from ch.events").scalar() == 1
