from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.errors import AlreadyExistsError, NotFoundError
from platybus.etl import LOCKS, history, run_pipeline
from platybus.etl.history import RunResult, StepResult
from platybus.scaffold import create_project
from tests.unit.etl.conftest import Writer, rows

Reload = Callable[[], Project]


def test_demo_template_end_to_end(engine: Engine, project: Project) -> None:
    run = run_pipeline(engine, project, "demo")
    assert run.ok, run.error
    assert [(s.kind, s.name, s.status) for s in run.steps] == [
        ("seed", "seed orders", "success"),
        ("model", "staging.stg_orders", "success"),
        ("model", "marts.sales_daily", "success"),
        ("check", "not_null(marts.sales_daily.day)", "success"),
        ("check", "not_null(marts.sales_daily.revenue)", "success"),
        ("check", "unique(marts.sales_daily.day)", "success"),
    ]
    assert run.steps[0].rows == 10
    assert rows(engine, "select count(*) from raw.orders") == [(10,)]
    assert rows(engine, "select sum(orders) from marts.sales_daily") == [(9,)]
    kinds = dict(
        rows(
            engine,
            "select table_name, table_type from information_schema.tables "
            "where table_schema in ('staging', 'marts')",
        )
    )
    assert kinds == {"stg_orders": "VIEW", "sales_daily": "BASE TABLE"}


def test_run_history_rows(engine: Engine, project: Project) -> None:
    seen: list[StepResult] = []
    run = run_pipeline(engine, project, "demo", trigger="cli", on_step=lambda _r, s: seen.append(s))
    assert len(seen) == len(run.steps)
    stored = history.get_run(engine, run.run_id)
    assert stored.status == "success"
    assert stored.trigger == "cli"
    assert stored.finished_at is not None and stored.duration_ms is not None
    assert [s.name for s in stored.steps] == [s.name for s in run.steps]
    assert "run finished: success" in stored.log
    raw_stats = rows(engine, "select stats from platybus_meta.runs")[0][0]
    assert isinstance(raw_stats, str)
    assert json.loads(raw_stats)["steps"][0]["kind"] == "seed"
    second = run_pipeline(engine, project, "demo")
    listed = history.list_runs(engine, pipeline="demo")
    assert [r.run_id for r in listed] == [second.run_id, run.run_id]
    assert history.last_runs(engine)["demo"].run_id == second.run_id
    assert history.list_runs(engine, status="failed") == []
    with pytest.raises(NotFoundError):
        history.get_run(engine, "nope")


def test_unknown_pipeline(engine: Engine, project: Project) -> None:
    with pytest.raises(NotFoundError):
        run_pipeline(engine, project, "missing")


def test_one_run_per_pipeline(engine: Engine, project: Project) -> None:
    assert LOCKS.reserve("demo")
    try:
        with pytest.raises(AlreadyExistsError):
            run_pipeline(engine, project, "demo")
    finally:
        LOCKS.release("demo")


def test_checks_pass_fail_warn(engine: Engine, project: Project, write: Writer) -> None:
    write(
        "pipelines/q.yml",
        """
        name: q
        seeds: [orders]
        transform:
          select: [stg_orders]
        checks:
          - model: raw.orders
            not_null: [id]
            unique: [id, [customer, status]]
            accepted_values:
              status: [completed, placed]
          - name: big_orders
            severity: warn
            sql: select * from {{ ref('stg_orders') }} where amount > 100
          - model: stg_orders
            accepted_values:
              status: [completed]
            severity: warn
        """,
    )
    run = run_pipeline(engine, project, "q")
    assert run.status == "failed"
    by_name = {s.name: s for s in run.steps}
    assert by_name["not_null(raw.orders.id)"].status == "success"
    assert by_name["unique(raw.orders.id)"].status == "success"
    dup = by_name["unique(raw.orders.(customer, status))"]
    assert dup.status == "failed" and dup.rows == 2  # alice+bob have repeat completed orders
    values = by_name["accepted_values(raw.orders.status)"]
    assert values.status == "failed" and values.rows == 1
    assert values.message is not None and "returned" in values.message
    assert by_name["big_orders"].status == "warn" and by_name["big_orders"].rows == 3
    assert by_name["accepted_values(stg_orders.status)"].status == "warn"
    assert run.error is not None and run.error.startswith("2 check(s) failed")


def test_warn_only_checks_do_not_fail(engine: Engine, project: Project, write: Writer) -> None:
    write(
        "pipelines/w.yml",
        """
        name: w
        seeds: [orders]
        checks:
          - {model: raw.orders, accepted_values: {status: [completed]}, severity: warn}
        """,
    )
    run = run_pipeline(engine, project, "w")
    assert run.ok, run.error
    assert run.steps[-1].status == "warn"


def test_step_failure_skips_rest(engine: Engine, project: Project, write: Writer) -> None:
    write("pipelines/f.yml", "name: f\nseeds: [missing]\ntransform: {}\n")
    run = run_pipeline(engine, project, "f")
    assert run.status == "failed"
    assert run.steps[0].status == "failed"
    assert (
        run.steps[0].message is not None and "seeds/missing.csv not found" in run.steps[0].message
    )
    assert {s.status for s in run.steps[1:]} == {"skipped"}
    assert history.get_run(engine, run.run_id).status == "failed"


def test_model_config_error_fails_run(engine: Engine, project: Project, write: Writer) -> None:
    write("models/marts/bad.sql", "select * from {{ ref('nope') }}")
    run = run_pipeline(engine, project, "demo")
    assert run.status == "failed"
    assert run.error is not None and "models/marts/bad.sql" in run.error


def test_select_override(engine: Engine, project: Project, write: Writer) -> None:
    write(
        "pipelines/demo.yml",
        """
        name: demo
        seeds: [orders]
        transform: {select: ["staging.*", "marts.*"]}
        checks:
          - model: marts.sales_daily
            unique: [day]
          - name: needs_mart
            sql: select * from {{ ref('sales_daily') }} where revenue < 0
          - name: raw_only
            sql: select * from {{ source('raw', 'orders') }} where id is null
        """,
    )
    run = run_pipeline(engine, project, "demo", select=["stg_orders"])
    assert [s.name for s in run.steps if s.kind == "model"] == ["staging.stg_orders"]
    assert run.select == ["stg_orders"]
    assert run.ok, run.error  # checks on marts.sales_daily (not built) are skipped
    assert [s.name for s in run.steps if s.kind == "check"] == ["raw_only"]


def test_incremental_model_and_materialization_changes(
    engine: Engine, project: Project, write: Writer
) -> None:
    write(
        "pipelines/i.yml",
        """
        name: i
        seeds: [orders]
        transform:
          select: [marts.inc, marts.inc_keyed, marts.flip]
        """,
    )
    write(
        "models/marts/inc.sql",
        """
        {{ config(materialized='incremental') }}
        select id, amount from {{ source('raw', 'orders') }}
        {% if is_incremental() %}where id > (select max(id) from {{ this }}){% endif %}
        """,
    )
    write(
        "models/marts/inc_keyed.sql",
        """
        {{ config(materialized='incremental', unique_key='customer') }}
        select customer, count(*) as n from {{ source('raw', 'orders') }} group by 1
        """,
    )
    write("models/marts/flip.sql", "{{ config(materialized='view') }} select 1 as x")
    first = run_pipeline(engine, project, "i")
    assert first.ok, first.error
    assert rows(engine, "select count(*) from marts.inc") == [(10,)]

    # New source rows arrive; incremental insert picks up only them.
    engine.run(
        "insert into raw.orders select id + 100, customer, created_at, amount, status "
        "from raw.orders where id <= 2"
    )
    write("models/marts/flip.sql", "{{ config(materialized='table') }} select 2 as x")
    write(
        "pipelines/i.yml",
        "name: i\ntransform:\n  select: [marts.inc, marts.inc_keyed, marts.flip]\n",
    )
    second = run_pipeline(engine, project, "i")
    assert second.ok, second.error
    steps = {s.name: s for s in second.steps}
    assert steps["marts.inc"].rows == 2
    assert steps["marts.inc"].message == "incremental insert"
    assert (
        steps["marts.inc_keyed"].message is not None and "merge" in steps["marts.inc_keyed"].message
    )
    assert rows(engine, "select count(*) from marts.inc") == [(12,)]
    assert rows(engine, "select n from marts.inc_keyed where customer = 'alice'") == [(4,)]
    assert rows(engine, "select count(*) from marts.inc_keyed") == [(6,)]
    assert rows(
        engine, "select table_type from information_schema.tables where table_name = 'flip'"
    ) == [("BASE TABLE",)]

    refreshed = run_pipeline(engine, project, "i", full_refresh=True)
    assert {s.name: s for s in refreshed.steps}["marts.inc"].message == "incremental (full build)"
    assert rows(engine, "select count(*) from marts.inc") == [(12,)]


def test_pipeline_vars_override_project_vars(
    engine: Engine, project: Project, write: Writer
) -> None:
    write("models/marts/cur.sql", "select '{{ var('currency') }}' as currency")
    write("pipelines/v.yml", "name: v\nvars: {currency: EUR}\ntransform: {select: [cur]}\n")
    assert run_pipeline(engine, project, "v").ok
    assert rows(engine, "select currency from marts.cur") == [("EUR",)]


def test_history_overlay_of_live_run(engine: Engine) -> None:
    run = RunResult(
        run_id="live1",
        pipeline="demo",
        trigger="api",
        status="queued",
        started_at=history.utcnow(),
    )
    history.insert_run(engine, run)
    live = RunResult(
        run_id="live1",
        pipeline="demo",
        trigger="api",
        status="running",
        started_at=history.utcnow(),
        steps=[StepResult("seed orders", "seed", "success", 10)],
    )
    history.set_live(live)
    try:
        assert history.get_run(engine, "live1").status == "running"
        assert history.get_run(engine, "live1").steps[0].rows == 10
    finally:
        history.drop_live("live1")
    assert history.get_run(engine, "live1").status == "queued"
    assert history.mark_interrupted(engine) == 1
    stale = history.get_run(engine, "live1")
    assert stale.status == "failed" and stale.error is not None and "interrupted" in stale.error


def test_jaffle_shop_example_end_to_end(tmp_path: Path) -> None:
    root = tmp_path / "shop"
    create_project(root, example="jaffle-shop")
    assert {p.stem for p in (root / "dashboards").glob("*.yml")} >= {"overview", "customers"}
    project = load_project(root)
    assert project.name == "jaffle-shop"
    with Engine.open(project) as engine:
        run = run_pipeline(engine, project, "jaffle")
        assert run.ok, run.error
        assert all(s.status == "success" for s in run.steps), run.steps
        assert rows(engine, "select count(*) from marts.orders") == [(1000,)]
        assert rows(engine, "select count(*) from marts.customers") == [(100,)]
        ((orders, revenue),) = rows(
            engine, "select sum(orders), sum(revenue) from marts.orders_daily"
        )
        assert orders == 1000
        assert isinstance(revenue, float) and revenue > 10_000
        types = dict(
            rows(
                engine,
                "select column_name, data_type from information_schema.columns "
                "where table_schema = 'marts' and table_name = 'orders_daily'",
            )
        )
        assert types == {"day": "DATE", "orders": "BIGINT", "revenue": "DOUBLE"}
        cols = [
            r[0]
            for r in rows(
                engine,
                "select column_name from information_schema.columns "
                "where table_schema = 'marts' and table_name = 'customers' "
                "order by ordinal_position",
            )
        ]
        assert cols == [
            "customer_id",
            "first_name",
            "last_name",
            "first_order",
            "most_recent_order",
            "number_of_orders",
            "lifetime_value",
        ]
        statuses = {r[0] for r in rows(engine, "select distinct status from marts.orders")}
        assert statuses <= {"placed", "shipped", "completed", "return_pending", "returned"}
