from __future__ import annotations

from collections.abc import Callable

import pyarrow as pa
import pytest

from platybus.config import Project
from platybus.engine import Engine
from platybus.etl import run_pipeline
from platybus.etl.watermarks import get_watermark, list_watermarks
from tests.unit.etl.conftest import (
    FakeArrowConnector,
    FakeDbConnector,
    FlakyConnector,
    Writer,
    rows,
)

MakeSrc = Callable[[str, str], None]
Reload = Callable[[], Project]

CONNECTIONS = """
src: fakedb://local/db
arrow: fakearrow://local
flaky: flaky://local
"""


@pytest.fixture
def setup(write: Writer, reload: Reload) -> Callable[[str], Project]:
    """Write connections.yml + pipelines/p.yml and return the reloaded project."""

    def _setup(pipeline: str) -> Project:
        write("connections.yml", CONNECTIONS)
        write("pipelines/p.yml", pipeline)
        return reload()

    return _setup


def _orders(ids: range, ts_offset: int = 0) -> str:
    return (
        "SELECT range AS id, 'v' || range AS v, "
        f"TIMESTAMP '2026-01-01' + to_hours(range + {ts_offset}) AS updated_at "
        f"FROM range({ids.start}, {ids.stop})"
    )


def test_full_and_append(
    engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc
) -> None:
    src_table("orders", _orders(range(0, 3)))
    project = setup(
        """
        name: p
        extract:
          - {from: src, table: src.orders, into: raw.full_copy, mode: full}
          - {from: src, table: src.orders, into: newschema.appended, mode: append}
        """
    )
    for _ in range(2):
        run = run_pipeline(engine, project, "p")
        assert run.ok, run.error
    assert rows(engine, "select count(*) from raw.full_copy") == [(3,)]
    assert rows(engine, "select count(*) from newschema.appended") == [(6,)]
    assert run.steps[0].rows == 3
    assert run.steps[0].message is not None and "replaced raw.full_copy" in run.steps[0].message
    assert FakeDbConnector.attached == 1  # attached once per engine


def test_incremental_watermark(
    engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc
) -> None:
    src_table("orders", _orders(range(0, 5)))
    project = setup(
        """
        name: p
        extract:
          - from: src
            query: select * from lake.src.orders
            into: raw.orders_inc
            mode: incremental
            cursor: updated_at
        """
    )
    first = run_pipeline(engine, project, "p")
    assert first.ok, first.error
    assert first.steps[0].rows == 5
    mark = get_watermark(engine, "p", "raw.orders_inc")
    assert mark is not None
    assert mark.value == "2026-01-01 04:00:00"
    assert mark.value_type == "TIMESTAMP"
    assert FakeDbConnector.requests[-1].cursor is not None
    assert FakeDbConnector.requests[-1].cursor.value is None

    # Nothing new: no rows, watermark unchanged.
    again = run_pipeline(engine, project, "p")
    assert again.steps[0].rows == 0
    assert FakeDbConnector.requests[-1].cursor.value == "2026-01-01 04:00:00"

    # New rows appear (and the connector's >= push-down re-sends the boundary row,
    # which the runner filters out defensively).
    src_table("orders", _orders(range(0, 8)))
    third = run_pipeline(engine, project, "p")
    assert third.steps[0].rows == 3
    assert rows(engine, "select count(*), count(distinct id) from raw.orders_inc") == [(8, 8)]
    mark = get_watermark(engine, "p", "raw.orders_inc")
    assert mark is not None and mark.value == "2026-01-01 07:00:00"

    # --full-refresh reloads everything.
    refreshed = run_pipeline(engine, project, "p", full_refresh=True)
    assert refreshed.steps[0].rows == 8
    assert rows(engine, "select count(*) from raw.orders_inc") == [(8,)]


def test_incremental_with_key_upserts(
    engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc
) -> None:
    src_table("orders", _orders(range(0, 3)))
    project = setup(
        """
        name: p
        extract:
          - {from: src, table: src.orders, into: raw.o, mode: incremental,
             cursor: updated_at, key: id}
        """
    )
    assert run_pipeline(engine, project, "p").ok
    # Row 2 is updated (newer timestamp, new value), row 3 is new.
    src_table(
        "orders",
        "SELECT * FROM (VALUES (0, 'v0', TIMESTAMP '2026-01-01 00:00:00'), "
        "(2, 'changed', TIMESTAMP '2026-02-01 00:00:00'), "
        "(3, 'v3', TIMESTAMP '2026-02-01 00:00:00')) t(id, v, updated_at)",
    )
    run = run_pipeline(engine, project, "p")
    assert run.ok, run.error
    assert run.steps[0].rows == 2
    assert rows(engine, "select id, v from raw.o order by id") == [
        (0, "v0"),
        (1, "v1"),
        (2, "changed"),
        (3, "v3"),
    ]


def test_merge_mode(engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc) -> None:
    src_table("dims", "SELECT * FROM (VALUES (1, 'a', 'x'), (2, 'b', 'y')) t(k1, k2, val)")
    project = setup(
        """
        name: p
        extract:
          - {from: src, table: src.dims, into: raw.dims, mode: merge, key: [k1, k2]}
        """
    )
    assert run_pipeline(engine, project, "p").ok
    src_table("dims", "SELECT * FROM (VALUES (2, 'b', 'Y2'), (3, 'c', 'z')) t(k1, k2, val)")
    run = run_pipeline(engine, project, "p")
    assert run.ok, run.error
    assert run.steps[0].message is not None and "merged on k1, k2" in run.steps[0].message
    assert rows(engine, "select k1, k2, val from raw.dims order by k1") == [
        (1, "a", "x"),
        (2, "b", "Y2"),
        (3, "c", "z"),
    ]
    # Re-running the same source is idempotent.
    assert run_pipeline(engine, project, "p").ok
    assert rows(engine, "select count(*) from raw.dims") == [(3,)]


def test_read_strategy_connector(engine: Engine, setup: Callable[[str], Project]) -> None:
    FakeArrowConnector.tables["events"] = pa.table({"id": [1, 2, 3], "kind": ["a", "b", "a"]})
    project = setup(
        """
        name: p
        extract:
          - {from: arrow, table: events, into: raw.events, mode: append}
        """
    )
    assert run_pipeline(engine, project, "p").ok
    FakeArrowConnector.tables["events"] = pa.table({"id": [4], "kind": ["c"]})
    assert run_pipeline(engine, project, "p").ok
    assert rows(engine, "select count(*), max(id) from raw.events") == [(4, 4)]


def test_retries_then_success(
    engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc
) -> None:
    src_table("orders", _orders(range(0, 2)))
    FlakyConnector.failures = 2
    project = setup(
        """
        name: p
        extract:
          - {from: flaky, table: orders, into: raw.flaky, retries: 2}
        """
    )
    run = run_pipeline(engine, project, "p")
    assert run.ok, run.error
    assert FlakyConnector.calls == 3
    assert run.log.count("attempt") == 2
    assert "hunter2" not in run.log


def test_retries_exhausted_fails_run(
    engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc
) -> None:
    src_table("orders", _orders(range(0, 2)))
    FlakyConnector.failures = 5
    project = setup(
        """
        name: p
        extract:
          - {from: flaky, table: orders, into: raw.flaky, retries: 1}
        """
    )
    run = run_pipeline(engine, project, "p")
    assert run.status == "failed"
    assert FlakyConnector.calls == 2
    assert run.error is not None and "temporary network error" in run.error
    assert "hunter2" not in run.error


def test_later_failure_does_not_reload_extracted_rows(
    engine: Engine, setup: Callable[[str], Project], src_table: MakeSrc, write: Writer
) -> None:
    src_table("orders", _orders(range(0, 3)))
    project = setup(
        """
        name: p
        extract:
          - {from: src, table: src.orders, into: raw.o, mode: incremental, cursor: updated_at}
        transform:
          select: [broken]
        """
    )
    write("models/marts/broken.sql", "select * from lake.raw.does_not_exist")
    run = run_pipeline(engine, project, "p")
    assert run.status == "failed"
    assert [s.status for s in run.steps][:2] == ["success", "failed"]
    # Regression: the watermark used to be committed only when the whole run
    # succeeded, so every run failing after the extract appended the same rows again.
    mark = get_watermark(engine, "p", "raw.o")
    assert mark is not None and mark.value == "2026-01-01 02:00:00"
    rerun = run_pipeline(engine, project, "p")
    assert rerun.status == "failed" and rerun.steps[0].rows == 0
    assert engine.execute("select count(*) from raw.o").scalar() == 3
    write("models/marts/broken.sql", "select 1 as ok")
    run = run_pipeline(engine, project, "p")
    assert run.ok, run.error
    assert engine.execute("select count(*) from raw.o").scalar() == 3
    marks = list_watermarks(engine, "p")
    assert [(m.target, m.value) for m in marks] == [("raw.o", "2026-01-01 02:00:00")]


def test_unknown_connection_fails_without_retries(
    engine: Engine, setup: Callable[[str], Project]
) -> None:
    project = setup(
        """
        name: p
        extract:
          - {from: nowhere, table: x, into: raw.x, retries: 3}
        """
    )
    run = run_pipeline(engine, project, "p")
    assert run.status == "failed"
    assert run.error is not None and "connection 'nowhere' is not defined" in run.error
    assert "attempt" not in run.log


def test_extract_timeout(engine: Engine, setup: Callable[[str], Project]) -> None:
    project = setup(
        """
        name: p
        extract:
          - from: src
            query: select count(*) as n from range(1000000000000) a
            into: raw.slow
            timeout: 0.2
            retries: 0
        """
    )
    run = run_pipeline(engine, project, "p")
    assert run.status == "failed"
    assert run.error is not None and "timeout" in run.error
